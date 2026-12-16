/**
 * Compare a draft with the revision that runs now (M31.2), and say when each
 * change would take effect on that run.
 *
 * The running revision comes from `GET /api/v1/strategies/running-revision`
 * through the library client (`listRunning`). Nothing here arms, disarms or
 * changes a run, paper or live; a live run's revision is shown with no
 * action and without suggesting the change applies by itself.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LibraryClient, OwnedDraftSummary, OwnedRevisionBytes, RunningRevision } from "./libraryClient";
import { RevisionCompare, changeTakesEffect } from "./RevisionCompare";

afterEach(cleanup);

const RUNNING_ID = "a".repeat(64);
const DRAFT_ID = "b".repeat(64);
const OTHER_RUNNING_ID = "c".repeat(64);

const RULES = "From the next closed bar Krellbot checks after you re-arm with this revision.";
const STOP_ON_PAPER =
  "After you re-arm with this revision. The run never lowers a resting stop: it raises one only on a bar where " +
  "this revision's entry rule holds, and only to this revision's stop when that is higher.";
// Live, and any run whose mode isn't paper: no direction is claimed, because a
// live venue may set every stop on the pair to the new price (Coinbase does).
const STOP =
  "After you re-arm with this revision. The run moves a resting stop only on a bar where this revision's entry " +
  "rule holds, and only to this revision's stop.";
const SIZE = "On the next entry after you re-arm with this revision. An open position keeps its size.";
const MARKET = "Only on a run armed with this revision. This run keeps its market and timeframe until it is disarmed.";
const NOT_TRADED = "Not used to decide trades.";
const REARM = "When you re-arm with this revision.";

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

const draftPack = {
  ...runningPack,
  label: "Trend follow tuned",
  timeframe: "4h",
  indicators: { sma: { fn: "sma", src: "close", len: 30 } },
  risk: { max_account_pct: 10, stop: { type: "pct", pct: 3 } },
  markets: [{ venue: "kraken", pair: "ETHUSD" }],
};

function summary(overrides: Partial<OwnedDraftSummary> = {}): OwnedDraftSummary {
  return {
    revision_id: DRAFT_ID,
    strategy_id: "trend-follow",
    parent_revision_id: null,
    state: "draft",
    runnable: false,
    created_at: "2026-12-10T10:00:00Z",
    id: "trend-follow",
    label: "Trend follow tuned",
    pair: "ETHUSD",
    timeframe: "4h",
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

function clientWith(
  runs: RunningRevision[] | Error,
  packs: Record<string, Record<string, unknown>> = {
    [RUNNING_ID]: runningPack,
    [DRAFT_ID]: draftPack,
  },
): FakeClient {
  return {
    listOwned: vi.fn(),
    getJson: vi.fn((revisionId: string): Promise<OwnedRevisionBytes> => {
      const pack = packs[revisionId];
      if (!pack) {
        return Promise.reject(new Error("library open failed: 404"));
      }
      return Promise.resolve({ revision_id: revisionId, state: "validated", bytes: JSON.stringify(pack) });
    }),
    listRunning: vi.fn((): Promise<RunningRevision[]> =>
      runs instanceof Error ? Promise.reject(runs) : Promise.resolve(runs),
    ),
  };
}

function renderCompare(client: LibraryClient, row: OwnedDraftSummary = summary()) {
  return render(<RevisionCompare client={client} rows={[row]} row={row} />);
}

function openRunning(): void {
  fireEvent.click(screen.getByTestId("revision-compare-mode-running"));
}

function changeRow(path: string): HTMLTableRowElement {
  const found = screen
    .getAllByTestId("revision-compare-running-change")
    .find((element) => element.getAttribute("data-path") === path);
  if (!found) {
    throw new Error(`no row for ${path}`);
  }
  return found as HTMLTableRowElement;
}

function takesEffect(path: string): string {
  return within(changeRow(path)).getByTestId("revision-compare-running-effect").textContent ?? "";
}

describe("RevisionCompare — the draft against the revision that runs now", () => {
  it("offers the comparison only when the client can read what runs", () => {
    const row = summary();
    const plain: LibraryClient = { listOwned: vi.fn(), getJson: vi.fn() };
    render(<RevisionCompare client={plain} rows={[row]} row={row} />);
    expect(screen.queryByTestId("revision-compare-mode-running")).toBeNull();
    expect(screen.getByTestId("revision-compare-run")).toBeTruthy();
  });

  it("diffs the draft against the running revision and says when each change takes effect", async () => {
    const client = clientWith([run()]);
    renderCompare(client);
    openRunning();

    await waitFor(() => expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(6));
    expect(client.listRunning).toHaveBeenCalledExactlyOnceWith("trend-follow");
    expect(client.getJson.mock.calls.map((call) => call[0]).sort()).toEqual([RUNNING_ID, DRAFT_ID].sort());

    expect(takesEffect("indicators.sma.len")).toBe(RULES);
    expect(takesEffect("risk.stop.pct")).toBe(STOP_ON_PAPER);
    expect(takesEffect("risk.max_account_pct")).toBe(SIZE);
    expect(takesEffect("markets[0].pair")).toBe(MARKET);
    expect(takesEffect("timeframe")).toBe(MARKET);
    expect(takesEffect("label")).toBe(NOT_TRADED);

    const stop = changeRow("risk.stop.pct");
    expect(stop.getAttribute("data-kind")).toBe("changed");
    expect(within(stop).getByTestId("revision-compare-running-previous").textContent).toBe("5");
    expect(within(stop).getByTestId("revision-compare-running-next").textContent).toBe("3");

    const mode = screen.getByTestId("revision-compare-running-mode").textContent ?? "";
    expect(mode).toBe("Running on paper on Kraken · SUI/USD. Nothing here changes that run.");
    expect(screen.getByTestId("revision-compare-running-summary").textContent).toContain(
      "6 differences from the revision running on Kraken · SUI/USD",
    );
  });

  it("keeps revision ids out of the sentences and in the Details rows", async () => {
    const client = clientWith([run()]);
    renderCompare(client);
    openRunning();
    await waitFor(() => expect(screen.getByTestId("revision-compare-running-summary")).toBeTruthy());

    for (const id of ["revision-compare-running-note", "revision-compare-running-mode", "revision-compare-running-summary"]) {
      const text = screen.getByTestId(id).textContent ?? "";
      expect(text).not.toContain(RUNNING_ID);
      expect(text).not.toContain(DRAFT_ID);
    }
    const details = screen.getByTestId("revision-compare-running-details") as HTMLDetailsElement;
    expect(details.tagName).toBe("DETAILS");
    expect(details.open).toBe(false);
    expect(within(details).getByTestId("revision-compare-running-details-running").textContent).toBe(RUNNING_ID);
    expect(within(details).getByTestId("revision-compare-running-details-draft").textContent).toBe(DRAFT_ID);
  });

  it("says it couldn't match the run to a saved revision when the API names none", async () => {
    const client = clientWith([run({ revision_id: null, reason: "not a saved revision" })]);
    renderCompare(client);
    openRunning();

    const unsaved = await screen.findByTestId("revision-compare-running-unsaved");
    expect(unsaved.textContent).toBe(
      "Krellbot couldn't match what runs on Kraken · SUI/USD to a saved revision, so this revision can't be " +
        "compared with it.",
    );
    const value = within(screen.getByTestId("revision-compare-running-details")).getByText(
      "couldn't match it to a saved revision",
    );
    expect(value.previousElementSibling?.textContent).toBe("Running revision");
    // A null can also mean the store couldn't be read: never claim the run trades an unsaved file.
    expect(screen.getByTestId("revision-compare").textContent ?? "").not.toContain("not a saved revision");
    expect(screen.queryByTestId("revision-compare-running-change")).toBeNull();
    expect(client.getJson).not.toHaveBeenCalled();
  });

  it("says so when the draft is the revision that runs", async () => {
    const client = clientWith([run({ revision_id: DRAFT_ID })]);
    renderCompare(client);
    openRunning();

    const same = await screen.findByTestId("revision-compare-running-same");
    expect(same.textContent).toBe("This revision is the one running on Kraken · SUI/USD.");
    expect(client.getJson).not.toHaveBeenCalled();
  });

  it("says so when nothing from this strategy is armed", async () => {
    const client = clientWith([]);
    renderCompare(client);
    openRunning();

    const none = await screen.findByTestId("revision-compare-running-none");
    expect(none.textContent).toBe("Nothing from this strategy is armed, so nothing runs to compare with.");
  });

  it("shows a live run's revision with no action and without saying the change applies by itself", async () => {
    const client = clientWith([run({ mode: "live" })]);
    renderCompare(client);
    openRunning();
    await waitFor(() => expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(6));

    const mode = screen.getByTestId("revision-compare-running-mode").textContent ?? "";
    expect(mode).toBe("Running live on Kraken · SUI/USD. Nothing here changes the live run.");
    // No steps to run it live: nothing in this build disarms a live run, and arming one is
    // refused while the release is paper-only.
    expect(mode).not.toContain("armed live");
    const region = screen.getByTestId("revision-compare");
    const buttons = within(region)
      .getAllByRole("button")
      .map((button) => button.textContent);
    expect(buttons).toEqual(["Two saved revisions", "This revision and what runs"]);
    expect(within(region).queryAllByRole("link")).toEqual([]);
    expect(region.querySelector("form")).toBeNull();
    expect(region.textContent ?? "").not.toMatch(/by itself|automatically|applies now|will apply|fresh|never lowers/i);
    expect(takesEffect("indicators.sma.len")).toBe(RULES);
    expect(takesEffect("risk.stop.pct")).toBe(STOP);
  });

  it("offers no action on a paper run either", async () => {
    const client = clientWith([run()]);
    renderCompare(client);
    openRunning();
    await waitFor(() => expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(6));

    const region = screen.getByTestId("revision-compare");
    const buttons = within(region)
      .getAllByRole("button")
      .map((button) => button.textContent);
    expect(buttons).toEqual(["Two saved revisions", "This revision and what runs"]);
    expect(within(region).queryAllByRole("link")).toEqual([]);
    expect(region.querySelector("form")).toBeNull();
  });

  it("lets the person pick between several runs of the strategy", async () => {
    const client = clientWith(
      [run(), run({ venue: "coinbase", pair: "SUI-USD", revision_id: OTHER_RUNNING_ID })],
      {
        [RUNNING_ID]: runningPack,
        [OTHER_RUNNING_ID]: { ...runningPack, timeframe: "4h" },
        [DRAFT_ID]: draftPack,
      },
    );
    renderCompare(client);
    openRunning();
    await waitFor(() => expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(6));

    const pick = screen.getByTestId("revision-compare-running-pick") as HTMLSelectElement;
    expect(Array.from(pick.options).map((option) => option.textContent)).toEqual([
      "Kraken · SUI/USD, on paper",
      "Coinbase · SUI/USD, on paper",
    ]);
    fireEvent.change(pick, { target: { value: pick.options[1].value } });

    await waitFor(() => expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(5));
    expect(screen.queryAllByTestId("revision-compare-running-change").map((row) => row.getAttribute("data-path"))).not.toContain(
      "timeframe",
    );
    expect(client.getJson).toHaveBeenCalledWith(OTHER_RUNNING_ID);
  });

  it("keeps the run picked last when an earlier pick's comparison finishes after it", async () => {
    const client = clientWith([
      run({ venue: "coinbase", pair: "SUI-USD", mode: "live", revision_id: OTHER_RUNNING_ID }),
      run(),
    ]);
    const readNow = client.getJson.getMockImplementation() as (id: string) => Promise<OwnedRevisionBytes>;
    let finishLive: (bytes: OwnedRevisionBytes) => void = () => undefined;
    client.getJson.mockImplementation((revisionId: string) =>
      revisionId === OTHER_RUNNING_ID
        ? new Promise<OwnedRevisionBytes>((resolve) => {
            finishLive = resolve;
          })
        : readNow(revisionId),
    );
    renderCompare(client);
    openRunning();
    // The live Coinbase run is picked first and its comparison is still reading.
    await waitFor(() => expect(client.getJson).toHaveBeenCalledWith(OTHER_RUNNING_ID));
    expect(screen.getByTestId("revision-compare-running-diff-loading")).toBeTruthy();

    const pick = screen.getByTestId("revision-compare-running-pick") as HTMLSelectElement;
    fireEvent.change(pick, { target: { value: pick.options[1].value } });
    await waitFor(() => expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(6));

    // The live run's comparison finishes last, with a pack that differs from the paper run's.
    await act(async () => {
      finishLive({
        revision_id: OTHER_RUNNING_ID,
        state: "validated",
        bytes: JSON.stringify({ ...runningPack, timeframe: "4h" }),
      });
    });

    expect(screen.getByTestId("revision-compare-running-mode").textContent).toBe(
      "Running on paper on Kraken · SUI/USD. Nothing here changes that run.",
    );
    expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(6);
    expect(takesEffect("timeframe")).toBe(MARKET);
    expect(takesEffect("risk.stop.pct")).toBe(STOP_ON_PAPER);
  });

  it("says plainly when what runs can't be read, with the raw text only under Details", async () => {
    const client = clientWith(new Error("armed list failed: 500"));
    renderCompare(client);
    openRunning();

    const error = await screen.findByTestId("revision-compare-running-error");
    expect(error.textContent).toBe("Krellbot couldn't read what runs now.");
    const details = screen.getByTestId("revision-compare-running-error-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.textContent).toContain("armed list failed: 500");
  });

  it("names a run of another mode plainly and claims no stop direction for it", async () => {
    const client = clientWith([run({ mode: "sandbox" })]);
    renderCompare(client);
    openRunning();
    await waitFor(() => expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(6));

    expect(screen.getByTestId("revision-compare-running-mode").textContent).toBe(
      "Running on Kraken · SUI/USD. Nothing here changes that run.",
    );
    expect(takesEffect("risk.stop.pct")).toBe(STOP);
  });

  it("says when no field differs from the revision that runs", async () => {
    const client = clientWith([run()], { [RUNNING_ID]: runningPack, [DRAFT_ID]: { ...runningPack } });
    renderCompare(client);
    openRunning();

    const identical = await screen.findByTestId("revision-compare-running-identical");
    expect(identical.textContent).toBe("No field differs from the revision running on Kraken · SUI/USD.");
    expect(screen.queryByTestId("revision-compare-running-change")).toBeNull();
  });

  it("says plainly when the two revisions can't be read, with the raw text only under Details", async () => {
    let fail: (reason: Error) => void = () => undefined;
    const client = clientWith([run()]);
    client.getJson.mockImplementation(
      () =>
        new Promise<OwnedRevisionBytes>((_resolve, reject) => {
          fail = reject;
        }),
    );
    renderCompare(client);
    openRunning();

    const loading = await screen.findByTestId("revision-compare-running-diff-loading");
    expect(loading.textContent).toBe("Comparing with what runs now…");
    fail(new Error("library open failed: 404"));

    const error = await screen.findByTestId("revision-compare-running-diff-error");
    expect(error.textContent).toBe("Krellbot couldn't read both revisions to compare them.");
    const details = screen.getByTestId("revision-compare-running-diff-error-details") as HTMLDetailsElement;
    expect(details.open).toBe(false);
    expect(details.textContent).toContain("library open failed: 404");
    expect(error.textContent).not.toContain("404");
    expect(screen.queryByTestId("revision-compare-running-change")).toBeNull();
  });

  it("goes back to the saved-revision comparison as it was", async () => {
    const client = clientWith([run()]);
    renderCompare(client);
    openRunning();
    await waitFor(() => expect(screen.getAllByTestId("revision-compare-running-change").length).toBe(6));

    fireEvent.click(screen.getByTestId("revision-compare-mode-saved"));
    expect(screen.queryByTestId("revision-compare-running")).toBeNull();
    expect(screen.getByTestId("revision-compare-left")).toBeTruthy();
    expect(screen.getByTestId("revision-compare-run")).toBeTruthy();
    expect(screen.getByTestId("revision-compare-mode-saved").getAttribute("aria-pressed")).toBe("true");
  });
});

describe("changeTakesEffect — when a change reaches a run, as the engine applies it", () => {
  it.each([
    ["indicators", RULES],
    ["indicators.fast.len", RULES],
    ["entry", RULES],
    ["entry.all[1][2]", RULES],
    ["exit[0]", RULES],
    ["risk.stop", STOP],
    ["risk.stop.type", STOP],
    ["risk.stop.mult", STOP],
    ["risk.max_account_pct", SIZE],
    ["markets", MARKET],
    ["markets[1]", MARKET],
    ["markets[0].venue", MARKET],
    ["timeframe", MARKET],
    ["label", NOT_TRADED],
    ["author", NOT_TRADED],
    ["version", REARM],
    ["parameters[0].values[1]", NOT_TRADED],
    ["schema_version", REARM],
    ["origin", NOT_TRADED],
  ])("%s", (path, expected) => {
    expect(changeTakesEffect(path)).toBe(expected);
  });

  it("tells only a paper run that no resting stop is lowered", () => {
    for (const path of ["risk.stop", "risk.stop.pct", "risk.stop.type"]) {
      expect(changeTakesEffect(path, "paper")).toBe(STOP_ON_PAPER);
      for (const mode of ["live", "sandbox", "", undefined]) {
        expect(changeTakesEffect(path, mode)).toBe(STOP);
      }
    }
    const others: Array<[string, string]> = [
      ["indicators.sma.len", RULES],
      ["risk.max_account_pct", SIZE],
      ["timeframe", MARKET],
      ["label", NOT_TRADED],
      ["version", REARM],
    ];
    for (const [path, expected] of others) {
      expect(changeTakesEffect(path, "paper")).toBe(expected);
      expect(changeTakesEffect(path, "live")).toBe(expected);
    }
  });

  it("never files a whole risk block, or the whole pack, under one field's timing", () => {
    expect(changeTakesEffect("risk")).toBe(REARM);
    expect(changeTakesEffect("")).toBe(REARM);
  });

  it("claims nothing more than a re-arm for a field it can't place", () => {
    for (const path of ["id", "mode.kind", "mode.targets[0].weight_pct", "risk.size.risk_percent", "rules.entry"]) {
      expect(changeTakesEffect(path)).toBe(REARM);
    }
  });

  it("reads a field name exactly, not by its prefix", () => {
    expect(changeTakesEffect("risk.stopper")).toBe(REARM);
    expect(changeTakesEffect("risk.max_account_pct_note")).toBe(REARM);
    expect(changeTakesEffect("timeframes")).toBe(REARM);
    expect(changeTakesEffect("entry_note")).toBe(REARM);
    expect(changeTakesEffect("labels")).toBe(REARM);
  });
});
