/**
 * Show the diff before arming a different revision (M31.1).
 *
 * Paper status's start form compares the revision it is about to start with
 * the pack bytes already armed on that venue and pair, read through the
 * existing `paper.export` command:
 *
 * - Nothing armed there: the form arms exactly as before, with no diff step.
 * - The same rules armed there: no diff step; the arm is sent as before and
 *   the engine's own refusal is shown.
 * - Another revision of the strategy running there: the path-level diff is
 *   shown and nothing is sent until the person confirms. Confirm re-reads the
 *   armed bytes, stops that run, then starts the picked revision. Cancel
 *   sends nothing and leaves the running arm as it was.
 * - Another strategy running there: unchanged, the start is refused.
 * - The armed bytes (or the picked revision) can't be read: the form says so
 *   and shows no diff. It may still send a plain start, which never stops
 *   anything: the engine refuses a second pack on one venue and pair.
 *
 * Transport note: every client here is an in-memory fake standing in for the
 * loopback paper API and the strategies library. No real engine state, keys,
 * orders or fills are exercised or implied by these tests.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { compareWithArmedPack, plainChangePath, type ArmRevisionReader } from "./ArmedRecordsList";
import { StatusPanel } from "./StatusPanel";
import {
  PaperCommandRefusalError,
  type PaperArmDraftSummary,
  type PaperArmInput,
  type PaperClient,
  type PaperCommandResult,
  type PaperStatus,
} from "./client";
import { diffRevisionPacks } from "../strategies/RevisionCompare";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

const VENUE = "kraken";
const PAIR = "SUIUSD";

/** The revision armed on kraken SUIUSD. */
const RUNNING = {
  schema_version: 1,
  id: "sma-cross",
  version: "1.0.0",
  label: "SMA cross",
  timeframe: "1h",
  origin: "Backtest fixture.",
  indicators: { sma2: { fn: "sma", src: "close", len: 2 } },
  entry: ["close", "crosses_above", "sma2"],
  exit: ["close", "crosses_below", "sma2"],
  risk: { max_account_pct: 100, stop: { type: "pct", pct: 50 } },
  markets: [{ venue: VENUE, pair: PAIR }],
};

/**
 * The revision picked in the form: the same strategy with a new indicator,
 * a new entry operand, a tighter stop and a new version; `origin` removed.
 */
const PICKED = {
  schema_version: 1,
  id: "sma-cross",
  version: "1.1.0",
  label: "SMA cross",
  timeframe: "1h",
  indicators: {
    sma2: { fn: "sma", src: "close", len: 2 },
    sma3: { fn: "sma", src: "close", len: 3 },
  },
  entry: ["close", "crosses_above", "sma3"],
  exit: ["close", "crosses_below", "sma2"],
  risk: { max_account_pct: 100, stop: { type: "pct", pct: 40 } },
  markets: [{ venue: VENUE, pair: PAIR }],
};

const pickedDraft: PaperArmDraftSummary = {
  revision_id: "rev-picked",
  strategy_id: "strat-sma",
  state: "validated",
  runnable: true,
  label: "SMA cross",
  pair: PAIR,
  timeframe: "1h",
  markets: [{ venue: VENUE, pair: PAIR }],
};

function ok(code: string): PaperCommandResult {
  return { schema_version: "1", code, ok: true, message: code, effect: "changed" };
}

function refused(code: string, message: string): PaperCommandResult {
  return { schema_version: "1", code, ok: false, message, effect: "refused" };
}

/**
 * A paper engine holding at most one pack on kraken SUIUSD, as on-disk bytes.
 * `arm` refuses while something is armed there (one pack per venue and pair);
 * `disarm` removes it; `paper.export` reads the bytes or refuses `not_armed`.
 */
function engine(running: Record<string, unknown> | null) {
  const state = {
    // Pretty-printed, as a file on disk would be: never the bytes the
    // library read returns, so the comparison is by value, not by text.
    armedBytes: running === null ? null : JSON.stringify(running, null, 2),
  };
  const status = (): PaperStatus =>
    state.armedBytes === null
      ? { schema_version: "1", armed: false, armed_count: 0 }
      : {
          schema_version: "1",
          armed: true,
          venue: VENUE,
          pair: PAIR,
          mode: "paper",
          entries_paused: false,
          pack_id: String((JSON.parse(state.armedBytes) as { id?: unknown }).id),
          armed_count: 1,
        };
  const client = {
    getStatus: vi.fn(async () => status()),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(async (): Promise<PaperCommandResult> => {
      state.armedBytes = null;
      return ok("disarmed");
    }),
    listOwnedDrafts: vi.fn(async () => [pickedDraft]),
    arm: vi.fn(async (_input: PaperArmInput): Promise<PaperCommandResult> => {
      if (state.armedBytes !== null) {
        return refused("already_armed", `already armed: ${VENUE} ${PAIR}`);
      }
      state.armedBytes = JSON.stringify(PICKED);
      return ok("armed");
    }),
    exportPaperPack: vi.fn(async (venue: string, pair: string) => {
      if (state.armedBytes === null) {
        throw new PaperCommandRefusalError("not_armed", `not armed: ${venue} ${pair}`);
      }
      return { filename: "sma-cross", bytes: state.armedBytes };
    }),
  };
  const reader = {
    getJson: vi.fn(async (revisionId: string) => ({
      revision_id: revisionId,
      state: "validated",
      bytes: JSON.stringify(PICKED),
    })),
  };
  return { client: client as typeof client & PaperClient, reader, state };
}

function renderPanel(client: PaperClient, reader: ArmRevisionReader, onPaperArmed?: () => void) {
  // Open in Run hands the picked revision over, which opens the start form
  // even while another run is shown.
  return render(
    <StatusPanel
      client={client}
      armRevisionReader={reader}
      preferredRevisionId="rev-picked"
      onPaperArmed={onPaperArmed}
    />,
  );
}

async function readySubmit(): Promise<HTMLButtonElement> {
  const submit = (await screen.findByTestId("paper-arm-submit")) as HTMLButtonElement;
  await waitFor(() => expect(submit.disabled).toBe(false));
  return submit;
}

async function showDiff(): Promise<HTMLElement> {
  fireEvent.click(await readySubmit());
  return screen.findByTestId("paper-arm-diff");
}

/** The element's text as a person reads it: whitespace collapsed. */
function textOf(element: Element | null): string {
  return (element?.textContent ?? "").replace(/\s+/g, " ").trim();
}

const ARM_PAYLOAD: PaperArmInput = {
  revision_id: "rev-picked",
  venue: VENUE,
  mode: "paper",
  paper_balance: "1000",
};

describe("arming with nothing armed on the market", () => {
  it("shows no diff step and arms exactly as before", async () => {
    const { client, reader } = engine(null);
    renderPanel(client, reader);

    fireEvent.click(await readySubmit());

    await waitFor(() => expect(client.arm).toHaveBeenCalledTimes(1));
    expect(client.arm).toHaveBeenCalledWith(ARM_PAYLOAD);
    expect(client.exportPaperPack).toHaveBeenCalledWith(VENUE, PAIR);
    // Nothing armed there: the picked revision is never read for a diff.
    expect(reader.getJson).not.toHaveBeenCalled();
    expect(client.disarm).not.toHaveBeenCalled();
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(screen.queryByTestId("paper-arm-diff-unreadable")).toBeNull();
  });

  it("arms as before with a client that can't read the armed bytes", async () => {
    const { client, reader } = engine(null);
    const legacy: PaperClient = { ...client, exportPaperPack: undefined };
    renderPanel(legacy, reader);

    fireEvent.click(await readySubmit());

    await waitFor(() => expect(client.arm).toHaveBeenCalledTimes(1));
    expect(client.arm).toHaveBeenCalledWith(ARM_PAYLOAD);
    expect(reader.getJson).not.toHaveBeenCalled();
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(screen.queryByTestId("paper-arm-diff-unreadable")).toBeNull();
  });
});

describe("re-arming the same rules", () => {
  it("needs no diff step: the start is sent and the engine's refusal is shown", async () => {
    const { client, reader } = engine(PICKED);
    renderPanel(client, reader);

    fireEvent.click(await readySubmit());

    await waitFor(() => expect(client.arm).toHaveBeenCalledTimes(1));
    expect(reader.getJson).toHaveBeenCalledWith("rev-picked");
    expect(textOf(await screen.findByTestId("paper-arm-error"))).toContain(`already armed: ${VENUE} ${PAIR}`);
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(client.disarm).not.toHaveBeenCalled();
  });
});

describe("arming a different revision of the strategy running on the market", () => {
  it("shows the path-level diff in plain paths and sends nothing until confirmed", async () => {
    const { client, reader } = engine(RUNNING);
    renderPanel(client, reader);

    const diff = await showDiff();

    expect(textOf(within(diff).getByRole("heading"))).toContain(
      `${VENUE} ${PAIR} already runs another revision of sma-cross`,
    );
    expect(textOf(screen.getByTestId("paper-arm-diff-summary"))).toContain(
      "5 differences from the running revision: 1 added, 1 removed, 3 changed.",
    );
    const rows = screen.getAllByTestId("paper-arm-diff-change");
    expect(rows.map((row) => row.getAttribute("data-path"))).toEqual([
      "entry[2]",
      "indicators.sma3",
      "origin",
      "risk.stop.pct",
      "version",
    ]);
    expect(rows.map((row) => row.getAttribute("data-kind"))).toEqual([
      "changed",
      "added",
      "removed",
      "changed",
      "changed",
    ]);
    // Paths read as words: no brackets, zero-based indexes or dots.
    expect(textOf(rows[0])).toContain("entry › item 3");
    expect(textOf(rows[0])).toContain("Running now: sma2");
    expect(textOf(rows[0])).toContain("This revision: sma3");
    expect(textOf(rows[3])).toContain("risk › stop › pct");
    expect(textOf(rows[3])).toContain("Running now: 50");
    expect(textOf(rows[3])).toContain("This revision: 40");
    expect(textOf(rows[1])).toContain("indicators › sma3");
    expect(textOf(rows[1])).toContain("Running now: not set");
    expect(textOf(rows[1])).toContain('This revision: {"fn":"sma","src":"close","len":3}');
    expect(textOf(rows[2])).toContain("Running now: Backtest fixture.");
    expect(textOf(rows[2])).toContain("This revision: not set");
    expect(textOf(screen.getByTestId("paper-arm-diff-effect"))).toContain(
      `Confirming stops the paper run on ${VENUE} ${PAIR}, then starts this revision there with a 1000 paper balance. If that start is refused, nothing runs on ${VENUE} ${PAIR} until you start a run again.`,
    );

    // Nothing is sent before the explicit confirm, and Start waits for it.
    expect(client.disarm).not.toHaveBeenCalled();
    expect(client.arm).not.toHaveBeenCalled();
    expect((screen.getByTestId("paper-arm-submit") as HTMLButtonElement).disabled).toBe(true);
    // Keyboard users land on the question they must answer.
    expect(document.activeElement).toBe(within(diff).getByRole("heading"));
  });

  it("cancel sends nothing and leaves the running arm untouched", async () => {
    const { client, reader, state } = engine(RUNNING);
    renderPanel(client, reader);
    await showDiff();
    const armedBefore = state.armedBytes;

    fireEvent.click(screen.getByTestId("paper-arm-diff-cancel"));

    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(client.disarm).not.toHaveBeenCalled();
    expect(client.arm).not.toHaveBeenCalled();
    expect(client.exportPaperPack).toHaveBeenCalledTimes(1);
    expect(state.armedBytes).toBe(armedBefore);
    const submit = screen.getByTestId("paper-arm-submit") as HTMLButtonElement;
    expect(submit.disabled).toBe(false);
    expect(document.activeElement).toBe(submit);
  });

  it("confirm re-reads the armed bytes, stops that run, then starts the picked revision", async () => {
    const { client, reader } = engine(RUNNING);
    const onPaperArmed = vi.fn();
    renderPanel(client, reader, onPaperArmed);
    await showDiff();

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    await waitFor(() => expect(client.arm).toHaveBeenCalledTimes(1));
    expect(client.exportPaperPack).toHaveBeenCalledTimes(2);
    expect(client.disarm).toHaveBeenCalledTimes(1);
    expect(client.disarm).toHaveBeenCalledWith(VENUE, PAIR);
    expect(client.arm).toHaveBeenCalledWith(ARM_PAYLOAD);
    const [reRead] = client.exportPaperPack.mock.invocationCallOrder.slice(-1);
    const [stop] = client.disarm.mock.invocationCallOrder;
    const [start] = client.arm.mock.invocationCallOrder;
    expect(reRead).toBeLessThan(stop);
    expect(stop).toBeLessThan(start);
    await waitFor(() => expect(onPaperArmed).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("paper-arm-diff")).toBeNull());
  });

  it("stops nothing when the armed bytes changed since the comparison", async () => {
    const { client, reader, state } = engine(RUNNING);
    renderPanel(client, reader);
    await showDiff();
    // Another tab re-armed the market with yet another revision.
    state.armedBytes = JSON.stringify({ ...RUNNING, version: "1.0.1" });

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    expect(textOf(await screen.findByTestId("paper-arm-diff-outcome"))).toContain(
      `What runs on ${VENUE} ${PAIR} changed since this comparison, so nothing was stopped. Press Start paper run to compare again.`,
    );
    expect(client.disarm).not.toHaveBeenCalled();
    expect(client.arm).not.toHaveBeenCalled();
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    // Nothing was stopped: Start is the next step and has focus.
    const submit = screen.getByTestId("paper-arm-submit") as HTMLButtonElement;
    await waitFor(() => expect(submit.disabled).toBe(false));
    expect(document.activeElement).toBe(submit);
  });

  it("starts nothing when the stop is refused, and says why", async () => {
    const { client, reader } = engine(RUNNING);
    client.disarm.mockResolvedValueOnce(refused("kill_switch_engaged", "kill switch engaged"));
    renderPanel(client, reader);
    await showDiff();

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    expect(textOf(await screen.findByTestId("paper-arm-diff-outcome"))).toContain(
      "kill switch engaged. Nothing was started.",
    );
    expect(client.arm).not.toHaveBeenCalled();
  });

  it("says the run was stopped when the picked revision's start is then refused", async () => {
    const { client, reader } = engine(RUNNING);
    client.arm.mockResolvedValueOnce(refused("over_reserved", "combined paper reservation would exceed account cash"));
    renderPanel(client, reader);
    await showDiff();

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    expect(textOf(await screen.findByTestId("paper-arm-replace-not-started"))).toContain(
      `Stopped the paper run on ${VENUE} ${PAIR}, but the revision you picked didn't start: combined paper reservation would exceed account cash.`,
    );
    expect(client.disarm).toHaveBeenCalledTimes(1);
    // The panel reads the market again instead of showing the stopped run as running.
    await waitFor(() => expect(screen.queryByTestId("paper-status-pack")).toBeNull());
  });

  it("withdraws the comparison when the form changes", async () => {
    const { client, reader } = engine(RUNNING);
    renderPanel(client, reader);
    await showDiff();

    fireEvent.change(screen.getByTestId("paper-arm-balance"), { target: { value: "2000" } });

    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(client.disarm).not.toHaveBeenCalled();
    expect(client.arm).not.toHaveBeenCalled();
  });
});

describe("another strategy running on the market", () => {
  it("keeps today's refusal: no diff, nothing stopped", async () => {
    const { client, reader } = engine({ ...RUNNING, id: "other-strategy" });
    renderPanel(client, reader);

    fireEvent.click(await readySubmit());

    await waitFor(() => expect(client.arm).toHaveBeenCalledTimes(1));
    expect(textOf(await screen.findByTestId("paper-arm-error"))).toContain(`already armed: ${VENUE} ${PAIR}`);
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(client.disarm).not.toHaveBeenCalled();
  });
});

describe("armed bytes that can't be read", () => {
  it("says so plainly, guesses no diff, and never stops the running arm", async () => {
    const { client, reader } = engine(RUNNING);
    client.exportPaperPack.mockRejectedValueOnce(
      new PaperCommandRefusalError("network_failure", "paper.export failed: 503"),
    );
    renderPanel(client, reader);

    fireEvent.click(await readySubmit());

    const note = await screen.findByTestId("paper-arm-diff-unreadable");
    expect(textOf(note)).toContain(
      `Couldn't read what runs on ${VENUE} ${PAIR} (paper.export failed: 503), so no comparison is shown.`,
    );
    expect(textOf(note)).toContain(
      `Starting doesn't stop anything: if a paper run trades ${VENUE} ${PAIR}, the start is refused.`,
    );
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    // A plain start may still go out; the engine refuses it while a pack is armed.
    await waitFor(() => expect(client.arm).toHaveBeenCalledTimes(1));
    expect(textOf(await screen.findByTestId("paper-arm-error"))).toContain("already armed");
    expect(client.disarm).not.toHaveBeenCalled();
  });

  it("treats armed bytes that aren't JSON as unreadable", async () => {
    const { client, reader } = engine(RUNNING);
    client.exportPaperPack.mockResolvedValueOnce({ filename: "sma-cross", bytes: "{not json" });
    renderPanel(client, reader);

    fireEvent.click(await readySubmit());

    expect(textOf(await screen.findByTestId("paper-arm-diff-unreadable"))).toContain(
      `Couldn't read what runs on ${VENUE} ${PAIR} (its pack isn't readable JSON), so no comparison is shown.`,
    );
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(client.disarm).not.toHaveBeenCalled();
  });

  it("says so when the picked revision can't be read", async () => {
    const { client, reader } = engine(RUNNING);
    reader.getJson.mockRejectedValueOnce(new Error("library open failed: 500"));
    renderPanel(client, reader);

    fireEvent.click(await readySubmit());

    expect(textOf(await screen.findByTestId("paper-arm-diff-unreadable"))).toContain(
      "Couldn't read the revision you picked (library open failed: 500), so no comparison is shown.",
    );
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(client.disarm).not.toHaveBeenCalled();
  });
});

describe("the comparison helpers", () => {
  it("exports RevisionCompare's path-level diff", () => {
    expect(diffRevisionPacks({ risk: { stop: 50 } }, { risk: { stop: 40 } })).toEqual([
      { path: "risk.stop", kind: "changed", previous: "50", next: "40" },
    ]);
  });

  it("reads each comparison outcome from paper.export and the picked revision", async () => {
    const market = { venue: VENUE, pair: PAIR };
    const none = engine(null);
    expect(await compareWithArmedPack(none.client, none.reader, market, "rev-picked")).toEqual({ kind: "nothing_armed" });

    const same = engine(PICKED);
    expect(await compareWithArmedPack(same.client, same.reader, market, "rev-picked")).toEqual({ kind: "same" });

    const other = engine({ ...RUNNING, id: "other-strategy" });
    expect(await compareWithArmedPack(other.client, other.reader, market, "rev-picked")).toEqual({
      kind: "other_strategy",
    });

    const different = engine(RUNNING);
    const result = await compareWithArmedPack(different.client, different.reader, market, "rev-picked");
    expect(result.kind).toBe("different");
    expect(result.kind === "different" ? result.changes : []).toEqual(diffRevisionPacks(RUNNING, PICKED));
  });

  it("writes paths in plain words", () => {
    expect(plainChangePath("risk.stop.pct")).toBe("risk › stop › pct");
    expect(plainChangePath("markets[0].pair")).toBe("markets › item 1 › pair");
    expect(plainChangePath("entry[2]")).toBe("entry › item 3");
    expect(plainChangePath("")).toBe("the whole strategy");
  });
});
