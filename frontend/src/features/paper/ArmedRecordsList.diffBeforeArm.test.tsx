/**
 * Show the diff before arming a different revision (M31.1).
 *
 * Paper status's start form compares the revision it is about to start with
 * the pack bytes already armed on that venue and pair, read through the
 * existing `paper.export` command:
 *
 * - Nothing armed there: the form arms exactly as before, with no diff step.
 * - The same rules, or another strategy, armed there: the form says so in
 *   plain words and sends nothing.
 * - Another revision of the strategy running there: the path-level diff, and
 *   nothing is sent until the person confirms. Confirm is offered only when a
 *   new start would lift no hold (new buys paused or held after Close
 *   position, a daily loss limit) and can start (kill switch off); otherwise
 *   the form says why. Confirm re-reads the armed bytes and the holds, stops
 *   that run, then starts the picked revision. Cancel sends nothing.
 * - A start that fails after the stop says what was left in place on that
 *   market, whichever market Paper status shows.
 * - The armed bytes (or the picked revision) can't be read: the form says so
 *   and shows no diff; raw transport text stays under a closed Details.
 *
 * Transport note: every client here is an in-memory fake standing in for the
 * loopback paper API, the strategies library and the paper capital read. No
 * real engine state, keys, orders or fills are exercised or implied.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  compareWithArmedPack,
  plainChangePath,
  type ArmCapitalReader,
  type ArmRevisionReader,
} from "./ArmedRecordsList";
import { StatusPanel } from "./StatusPanel";
import { STOP_RUN_DISCLOSURE } from "./stopRunDisclosure";
import {
  PaperCommandRefusalError,
  type PaperArmDraftSummary,
  type PaperArmInput,
  type PaperCapital,
  type PaperClient,
  type PaperCommandResult,
  type PaperDailyLossLimit,
  type PaperStatus,
  type PaperStatusSelect,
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
const WHERE = `${VENUE} ${PAIR}`;

/** Another run, on another market, that Paper status may be showing. */
const ETH = { venue: "coinbase", pair: "ETH-USD", pack_id: "eth-breakout" };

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

const otherDraft: PaperArmDraftSummary = {
  ...pickedDraft,
  revision_id: "rev-other",
  label: "SMA cross, wider",
};

function ok(code: string): PaperCommandResult {
  return { schema_version: "1", code, ok: true, message: code, effect: "changed" };
}

function refused(code: string, message: string): PaperCommandResult {
  return { schema_version: "1", code, ok: false, message, effect: "refused" };
}

type EngineOptions = {
  /** The capital read's `next_buy` for the kraken run. */
  nextBuy?: string;
  /** The kraken run's daily loss limit percent, or null for none. */
  lossLimit?: string | null;
  /** The kraken run's starting cash as the capital read quotes it. */
  startingCash?: string | null;
  /** Also arm ETH on coinbase. */
  withEth?: boolean;
};

/**
 * A paper engine holding at most one pack on kraken SUIUSD, as on-disk bytes,
 * and optionally an ETH run on coinbase. `arm` refuses while something is
 * armed on kraken (one pack per venue and pair); `disarm` removes it and
 * leaves its position in place; `paper.export` reads the bytes or refuses
 * `not_armed`. The capital and loss-limit reads report the kraken run's holds.
 */
function engine(running: Record<string, unknown> | null, options: EngineOptions = {}) {
  const state = {
    // Pretty-printed, as a file on disk would be: never the bytes the
    // library read returns, so the comparison is by value, not by text.
    armedBytes: running === null ? null : JSON.stringify(running, null, 2),
    nextBuy: options.nextBuy ?? "can_buy",
    lossLimit: options.lossLimit ?? null,
    startingCash: options.startingCash === undefined ? "1000" : options.startingCash,
    stoppedKraken: false,
    withEth: options.withEth === true,
  };
  const krakenPackId = (): string =>
    String((JSON.parse(state.armedBytes ?? "{}") as { id?: unknown }).id ?? "");
  const krakenStatus = (count: number): PaperStatus =>
    state.armedBytes === null
      ? { schema_version: "1", armed: false, armed_count: count }
      : {
          schema_version: "1",
          armed: true,
          venue: VENUE,
          pair: PAIR,
          mode: "paper",
          entries_paused: false,
          pack_id: krakenPackId(),
          armed_count: count,
        };
  const status = (select?: PaperStatusSelect): PaperStatus => {
    const count = (state.armedBytes === null ? 0 : 1) + (state.withEth ? 1 : 0);
    const eth: PaperStatus = { schema_version: "1", armed: true, ...ETH, mode: "paper", entries_paused: false, armed_count: count };
    if (select !== undefined && select.venue === ETH.venue && select.pair === ETH.pair) {
      return state.withEth ? eth : { schema_version: "1", armed: false, armed_count: count };
    }
    if (select === undefined && state.armedBytes === null && state.withEth) {
      return eth;
    }
    return krakenStatus(count);
  };
  const client = {
    getStatus: vi.fn(async (select?: PaperStatusSelect) => status(select)),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(async (): Promise<PaperCommandResult> => {
      state.armedBytes = null;
      state.stoppedKraken = true;
      return ok("disarmed");
    }),
    listOwnedDrafts: vi.fn(async () => [pickedDraft, otherDraft]),
    arm: vi.fn(async (_input: PaperArmInput): Promise<PaperCommandResult> => {
      if (state.armedBytes !== null) {
        return refused("over_reserved", "combined paper reservation would exceed account cash");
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
    getDailyLossLimit: vi.fn(async (select: PaperStatusSelect): Promise<PaperDailyLossLimit> => {
      const kraken = select.venue === VENUE && select.pair === PAIR;
      if (kraken && state.armedBytes === null) {
        return { schema_version: "1", armed: false };
      }
      return {
        schema_version: "1",
        armed: true,
        venue: select.venue,
        pair: select.pair,
        mode: "paper",
        daily_loss_limit_pct: kraken ? state.lossLimit : null,
        limit_amount: null,
        code: null,
        reason: null,
      };
    }),
    getLeftInPlace: vi.fn(async (select: PaperStatusSelect) =>
      state.stoppedKraken && select.venue === VENUE && select.pair === PAIR
        ? [{ venue: VENUE, pair: PAIR, pack_id: "sma-cross", left_in_place: { asset: "SUI", qty: "12.5", stop: "1.20" } }]
        : [],
    ),
  };
  const capital = {
    getCapital: vi.fn(async (): Promise<PaperCapital> => ({
      config: "ok",
      reservations: { check: "matches", pool: "10000", reserved: "1000", listed: "1000", left_to_reserve: "9000", over_reserved: null, quotes: ["USD"] },
      arms:
        state.armedBytes === null
          ? []
          : [
              {
                position: 1,
                venue_order: 1,
                venue: VENUE,
                pair: PAIR,
                pack_id: krakenPackId(),
                quote: "USD",
                cap_pct: "100",
                starting_cash: state.startingCash,
                commitment: state.startingCash,
                next_buy: state.nextBuy,
              },
            ],
      wallets: [],
      skipped: [],
    })),
  };
  const reader = {
    getJson: vi.fn(async (revisionId: string) => ({
      revision_id: revisionId,
      state: "validated",
      bytes: JSON.stringify(PICKED),
    })),
  };
  return { client: client as typeof client & PaperClient, reader, capital, state };
}

type Engine = ReturnType<typeof engine>;

function panel(
  { client, reader, capital }: Pick<Engine, "client" | "reader" | "capital">,
  props: { select?: PaperStatusSelect; onPaperArmed?: () => void; preferredRevisionId?: string } = {},
) {
  // Open in Run hands the picked revision over, which opens the start form
  // even while another run is shown.
  return (
    <StatusPanel
      client={client}
      armRevisionReader={reader as ArmRevisionReader}
      armCapitalReader={capital as ArmCapitalReader}
      preferredRevisionId={props.preferredRevisionId ?? "rev-picked"}
      select={props.select}
      onPaperArmed={props.onPaperArmed}
    />
  );
}

function renderPanel(e: Pick<Engine, "client" | "reader" | "capital">, props: Parameters<typeof panel>[1] = {}) {
  return render(panel(e, props));
}

async function readySubmit(): Promise<HTMLButtonElement> {
  const submit = (await screen.findByTestId("paper-arm-submit")) as HTMLButtonElement;
  await waitFor(() => expect(submit.disabled).toBe(false));
  return submit;
}

async function showDiff(balance?: string): Promise<HTMLElement> {
  const submit = await readySubmit();
  if (balance !== undefined) {
    fireEvent.change(screen.getByTestId("paper-arm-balance"), { target: { value: balance } });
  }
  fireEvent.click(submit);
  return screen.findByTestId("paper-arm-diff");
}

/** The element's text as a person reads it: whitespace collapsed. */
function textOf(element: Element | null): string {
  return (element?.textContent ?? "").replace(/\s+/g, " ").trim();
}

/** The raw text under the element's Details, which must be closed. */
function closedDetail(element: HTMLElement): string {
  const details = within(element).getByTestId("paper-arm-diff-detail") as HTMLDetailsElement;
  expect(details.tagName).toBe("DETAILS");
  expect(details.open).toBe(false);
  return textOf(details);
}

async function settle(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

const ARM_PAYLOAD: PaperArmInput = {
  revision_id: "rev-picked",
  venue: VENUE,
  mode: "paper",
  paper_balance: "1000",
};

describe("arming with nothing armed on the market", () => {
  it("shows no diff step and arms exactly as before", async () => {
    const e = engine(null);
    renderPanel(e);

    fireEvent.click(await readySubmit());

    await waitFor(() => expect(e.client.arm).toHaveBeenCalledTimes(1));
    expect(e.client.arm).toHaveBeenCalledWith(ARM_PAYLOAD);
    expect(e.client.exportPaperPack).toHaveBeenCalledWith(VENUE, PAIR);
    // Nothing armed there: nothing else is read for a diff.
    expect(e.reader.getJson).not.toHaveBeenCalled();
    expect(e.capital.getCapital).not.toHaveBeenCalled();
    expect(e.client.disarm).not.toHaveBeenCalled();
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(screen.queryByTestId("paper-arm-diff-unreadable")).toBeNull();
  });

  it("arms as before with a client that can't read the armed bytes", async () => {
    const e = engine(null);
    const legacy = { ...e.client, exportPaperPack: undefined } as unknown as typeof e.client;
    renderPanel({ ...e, client: legacy });

    fireEvent.click(await readySubmit());

    await waitFor(() => expect(e.client.arm).toHaveBeenCalledTimes(1));
    expect(e.client.arm).toHaveBeenCalledWith(ARM_PAYLOAD);
    expect(e.reader.getJson).not.toHaveBeenCalled();
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(screen.queryByTestId("paper-arm-diff-unreadable")).toBeNull();
  });
});

describe("the same rules already armed on the market", () => {
  it("says so plainly and sends nothing", async () => {
    const e = engine(PICKED);
    renderPanel(e);

    fireEvent.click(await readySubmit());

    expect(textOf(await screen.findByTestId("paper-arm-error"))).toBe(
      `This revision is already armed on ${WHERE}, so there is nothing to start.`,
    );
    expect(e.reader.getJson).toHaveBeenCalledWith("rev-picked");
    expect(e.client.arm).not.toHaveBeenCalled();
    expect(e.client.disarm).not.toHaveBeenCalled();
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
  });
});

describe("arming a different revision of the strategy running on the market", () => {
  it("shows the path-level diff in plain paths, the stop disclosure, and sends nothing until confirmed", async () => {
    const e = engine(RUNNING);
    renderPanel(e);

    const diff = await showDiff();

    expect(diff.tagName).toBe("DIV");
    expect(diff.getAttribute("role")).toBe("region");
    expect(textOf(within(diff).getByRole("heading"))).toBe(`${WHERE} already runs another revision of sma-cross`);
    expect(textOf(screen.getByTestId("paper-arm-diff-summary"))).toBe(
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
    // The same balance as the running run: no balance line.
    expect(screen.queryByTestId("paper-arm-diff-balance")).toBeNull();
    // Confirm is a Stop: it carries the house stop text, word for word.
    const effect = screen.getByTestId("paper-arm-diff-effect");
    expect(textOf(effect)).toBe(
      `Confirming stops the paper run on ${WHERE}, then starts this revision there with a 1000 paper balance. ` +
        "If that start is refused, the original strategy keeps managing exits on paper ticks until its position is sold.",
    );
    const stopNote = screen.getByTestId("paper-arm-diff-stop-disclosure");
    expect(stopNote.textContent).toBe(STOP_RUN_DISCLOSURE);
    const confirm = screen.getByTestId("paper-arm-diff-confirm");
    expect(confirm.getAttribute("aria-describedby")).toBe(`${effect.id} ${stopNote.id}`);

    // Nothing is sent before the explicit confirm, and Start waits for it.
    expect(e.client.disarm).not.toHaveBeenCalled();
    expect(e.client.arm).not.toHaveBeenCalled();
    expect((screen.getByTestId("paper-arm-submit") as HTMLButtonElement).disabled).toBe(true);
    // Keyboard users land on the question they must answer.
    expect(document.activeElement).toBe(within(diff).getByRole("heading"));
  });

  it("shows a changed paper balance as a line in the diff", async () => {
    const e = engine(RUNNING, { startingCash: "1000.00" });
    renderPanel(e);

    await showDiff("2500");

    expect(textOf(screen.getByTestId("paper-arm-diff-summary"))).toContain("The paper balance changes too.");
    const balance = screen.getByTestId("paper-arm-diff-balance");
    expect(textOf(balance)).toBe("paper balance changed Running now: 1000.00 This start: 2500");
    expect(textOf(screen.getByTestId("paper-arm-diff-effect"))).toContain("with a 2500 paper balance");
  });

  it("cancel sends nothing and leaves the running arm untouched", async () => {
    const e = engine(RUNNING);
    renderPanel(e);
    await showDiff();
    const armedBefore = e.state.armedBytes;

    fireEvent.click(screen.getByTestId("paper-arm-diff-cancel"));

    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    await settle();
    expect(e.client.disarm).not.toHaveBeenCalled();
    expect(e.client.arm).not.toHaveBeenCalled();
    expect(e.client.exportPaperPack).toHaveBeenCalledTimes(1);
    expect(e.state.armedBytes).toBe(armedBefore);
    const submit = screen.getByTestId("paper-arm-submit") as HTMLButtonElement;
    expect(submit.disabled).toBe(false);
    expect(document.activeElement).toBe(submit);
  });

  it("confirm re-reads the armed bytes and holds, stops that run, then starts the picked revision with the shown balance", async () => {
    const e = engine(RUNNING);
    const onPaperArmed = vi.fn();
    renderPanel(e, { onPaperArmed });
    await showDiff("2500");

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    await waitFor(() => expect(e.client.arm).toHaveBeenCalledTimes(1));
    expect(e.client.exportPaperPack).toHaveBeenCalledTimes(2);
    expect(e.capital.getCapital).toHaveBeenCalledTimes(2);
    expect(e.client.disarm).toHaveBeenCalledTimes(1);
    expect(e.client.disarm).toHaveBeenCalledWith(VENUE, PAIR);
    expect(e.client.arm).toHaveBeenCalledWith({ ...ARM_PAYLOAD, paper_balance: "2500" });
    const [reRead] = e.client.exportPaperPack.mock.invocationCallOrder.slice(-1);
    const [holdsReRead] = e.capital.getCapital.mock.invocationCallOrder.slice(-1);
    const [stop] = e.client.disarm.mock.invocationCallOrder;
    const [start] = e.client.arm.mock.invocationCallOrder;
    expect(reRead).toBeLessThan(stop);
    expect(holdsReRead).toBeLessThan(stop);
    expect(stop).toBeLessThan(start);
    await waitFor(() => expect(onPaperArmed).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("paper-arm-diff")).toBeNull());
    // The balance it started with is offered again next time, as after any start.
    expect(window.localStorage.getItem("krellbot.paper.lastArmedBalance")).toBe("2500");
  });

  it("withdraws the comparison when the form changes", async () => {
    const e = engine(RUNNING);
    renderPanel(e);
    await showDiff();

    fireEvent.change(screen.getByTestId("paper-arm-balance"), { target: { value: "2000" } });

    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(e.client.disarm).not.toHaveBeenCalled();
    expect(e.client.arm).not.toHaveBeenCalled();
  });

  it("drops a comparison that finishes after the form changed", async () => {
    const e = engine(RUNNING);
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const read = e.client.exportPaperPack.getMockImplementation()!;
    e.client.exportPaperPack.mockImplementationOnce(async (venue: string, pair: string) => {
      await gate;
      return read(venue, pair);
    });
    const view = renderPanel(e);
    fireEvent.click(await readySubmit());
    await waitFor(() => expect(e.client.exportPaperPack).toHaveBeenCalledTimes(1));

    // Library → Open in Run hands over another revision while the read is out.
    view.rerender(panel(e, { preferredRevisionId: "rev-other" }));
    await waitFor(() =>
      expect((screen.getByTestId("paper-arm-revision") as HTMLSelectElement).value).toBe("rev-other"),
    );
    release();
    await settle();

    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(e.client.arm).not.toHaveBeenCalled();
    expect(e.client.disarm).not.toHaveBeenCalled();
  });
});

describe("Stop and start isn't offered when a new start would lift a hold or can't start", () => {
  const cases: Array<[string, EngineOptions, string]> = [
    [
      "new buys are paused",
      { nextBuy: "paused" },
      `New buys are paused on ${WHERE}, and starting this revision would turn them back on. So Stop and start isn't offered here. To start this revision there, stop that run yourself first.`,
    ],
    [
      "new buys are held after Close position",
      { nextBuy: "closed" },
      `New buys on ${WHERE} are held since you closed its position, and starting this revision would lift that hold. So Stop and start isn't offered here. To start this revision there, stop that run yourself first.`,
    ],
    [
      "a daily loss limit is set",
      { lossLimit: "5" },
      `${WHERE} has a 5% daily loss limit, and starting this revision would remove it. So Stop and start isn't offered here. To start this revision there, stop that run yourself first.`,
    ],
    [
      "the kill switch is on",
      { nextBuy: "kill_switch" },
      "The kill switch is on, so a new run can't start: stopping this one would leave nothing armed there. So Stop and start isn't offered here. Release the kill switch first.",
    ],
  ];

  for (const [name, options, sentence] of cases) {
    it(`while ${name}: the diff shows, with why, and nothing is sent`, async () => {
      const e = engine(RUNNING, options);
      renderPanel(e);

      const diff = await showDiff();

      expect(screen.getAllByTestId("paper-arm-diff-change")).toHaveLength(5);
      expect(textOf(within(diff).getByTestId("paper-arm-diff-hold"))).toBe(sentence);
      expect(within(diff).queryByTestId("paper-arm-diff-confirm")).toBeNull();
      expect(within(diff).queryByTestId("paper-arm-diff-detail")).toBeNull();
      const close = within(diff).getByTestId("paper-arm-diff-cancel");
      expect(textOf(close)).toBe("Close");
      fireEvent.click(close);
      expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
      await settle();
      expect(e.client.disarm).not.toHaveBeenCalled();
      expect(e.client.arm).not.toHaveBeenCalled();
    });
  }

  it("names every hold at once", async () => {
    const e = engine(RUNNING, { nextBuy: "paused", lossLimit: "2.5" });
    renderPanel(e);

    const diff = await showDiff();

    const hold = textOf(within(diff).getByTestId("paper-arm-diff-hold"));
    expect(hold).toContain(`New buys are paused on ${WHERE}`);
    expect(hold).toContain(`${WHERE} has a 2.5% daily loss limit`);
  });

  it("while the holds can't be read: says so, keeps the raw text under a closed Details, and offers nothing", async () => {
    const e = engine(RUNNING);
    e.capital.getCapital.mockRejectedValueOnce(new Error("paper capital read failed: 503"));
    renderPanel(e);

    const diff = await showDiff();

    expect(textOf(within(diff).getByTestId("paper-arm-diff-hold"))).toBe(
      `Couldn't check ${WHERE} for paused buys, a daily loss limit or the kill switch. So Stop and start isn't offered here. To start this revision there, stop that run yourself first.`,
    );
    expect(closedDetail(diff)).toContain("paper capital read failed: 503");
    expect(within(diff).queryByTestId("paper-arm-diff-confirm")).toBeNull();
    expect(e.client.disarm).not.toHaveBeenCalled();
  });

  it("stops nothing when a hold appears between the comparison and the confirm", async () => {
    const e = engine(RUNNING);
    renderPanel(e);
    await showDiff();
    // New buys paused from another panel after the diff was shown.
    e.state.nextBuy = "paused";

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    expect(textOf(await screen.findByTestId("paper-arm-diff-outcome-text"))).toBe(
      `New buys are paused on ${WHERE}, and starting this revision would turn them back on. Nothing was stopped. To start this revision there, stop that run yourself first.`,
    );
    expect(e.client.disarm).not.toHaveBeenCalled();
    expect(e.client.arm).not.toHaveBeenCalled();
  });
});

describe("what a confirm does when something goes wrong", () => {
  it("stops nothing when the armed bytes changed since the comparison", async () => {
    const e = engine(RUNNING);
    renderPanel(e);
    await showDiff();
    // Another tab re-armed the market with yet another revision.
    e.state.armedBytes = JSON.stringify({ ...RUNNING, version: "1.0.1" });

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    expect(textOf(await screen.findByTestId("paper-arm-diff-outcome-text"))).toBe(
      `What runs on ${WHERE} changed since this comparison, so nothing was stopped. Press Start paper run to compare again.`,
    );
    expect(e.client.disarm).not.toHaveBeenCalled();
    expect(e.client.arm).not.toHaveBeenCalled();
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    // Nothing was stopped: Start is the next step and has focus.
    const submit = screen.getByTestId("paper-arm-submit") as HTMLButtonElement;
    await waitFor(() => expect(submit.disabled).toBe(false));
    expect(document.activeElement).toBe(submit);
  });

  it("stops nothing when the run was stopped elsewhere before the confirm", async () => {
    const e = engine(RUNNING);
    renderPanel(e);
    await showDiff();
    // Stopped from the fleet or the armed records after the diff was shown.
    e.state.armedBytes = null;

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    expect(textOf(await screen.findByTestId("paper-arm-diff-outcome-text"))).toBe(
      `What runs on ${WHERE} changed since this comparison, so nothing was stopped. Press Start paper run to compare again.`,
    );
    expect(e.client.disarm).not.toHaveBeenCalled();
    expect(e.client.arm).not.toHaveBeenCalled();
  });

  it("stops nothing when the armed bytes can't be read again, with the raw text under a closed Details", async () => {
    const e = engine(RUNNING);
    renderPanel(e);
    await showDiff();
    e.client.exportPaperPack.mockRejectedValueOnce(
      new PaperCommandRefusalError("network_failure", "paper.export failed: 502"),
    );

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    const outcome = await screen.findByTestId("paper-arm-diff-outcome");
    expect(textOf(within(outcome).getByTestId("paper-arm-diff-outcome-text"))).toBe(
      `Couldn't read what runs on ${WHERE} again, so nothing was stopped.`,
    );
    expect(closedDetail(outcome)).toContain("paper.export failed: 502");
    expect(e.client.disarm).not.toHaveBeenCalled();
    expect(e.client.arm).not.toHaveBeenCalled();
  });

  it("starts nothing when the stop is refused, and says why", async () => {
    const e = engine(RUNNING);
    e.client.disarm.mockResolvedValueOnce(refused("stored_mode_not_paper", "stored mode is 'live'"));
    renderPanel(e);
    await showDiff();

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    expect(textOf(await screen.findByTestId("paper-arm-diff-outcome-text"))).toBe(
      "stored mode is 'live'. Nothing was started.",
    );
    expect(e.client.arm).not.toHaveBeenCalled();
  });

  it("starts nothing when the stop's outcome is unknown", async () => {
    const e = engine(RUNNING);
    e.client.disarm.mockRejectedValueOnce(new Error("paper.disarm failed: 500"));
    renderPanel(e);
    await showDiff();

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    const outcome = await screen.findByTestId("paper-arm-diff-outcome");
    expect(textOf(within(outcome).getByTestId("paper-arm-diff-outcome-text"))).toBe(
      "Stop paper run outcome unknown, and nothing was started. Refresh status to see the server state before retrying.",
    );
    expect(closedDetail(outcome)).toContain("paper.disarm failed: 500");
    await settle();
    expect(e.client.arm).not.toHaveBeenCalled();
    expect(screen.queryByTestId("paper-arm-replace-not-started")).toBeNull();
  });

  it("says what the stop left in place when the start is then refused, and reads the market again", async () => {
    const e = engine(RUNNING);
    e.client.arm.mockResolvedValueOnce(refused("minimum_not_met", "cap cannot meet the pair minimum"));
    renderPanel(e);
    await showDiff();

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    expect(textOf(await screen.findByTestId("paper-arm-replace-not-started-text"))).toBe(
      `Stopped the paper run on ${WHERE}, but the revision you picked didn't start: cap cannot meet the pair minimum. ` +
        "Left in place when you stopped this run: 12.5 SUI, stop at 1.20. The strategy keeps managing exits on paper ticks until this position is sold. " +
        `Starting a new revision on ${WHERE} transfers exit management to that revision.`,
    );
    expect(e.client.getLeftInPlace).toHaveBeenCalledWith({ venue: VENUE, pair: PAIR });
    expect(e.client.disarm).toHaveBeenCalledTimes(1);
    // The panel reads the market again instead of showing the stopped run as running.
    await waitFor(() => expect(screen.queryByTestId("paper-status-pack")).toBeNull());
  });

  it("says what the stop left in place even while Paper status shows another market", async () => {
    const e = engine(RUNNING, { withEth: true });
    e.client.arm.mockResolvedValueOnce(refused("over_reserved", "combined paper reservation would exceed account cash"));
    renderPanel(e, { select: { venue: ETH.venue, pair: ETH.pair } });
    await waitFor(() => expect(textOf(screen.queryByTestId("paper-status-pack"))).toBe(`eth-breakout on coinbase ETH-USD`));
    await showDiff();

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    const notice = textOf(await screen.findByTestId("paper-arm-replace-not-started-text"));
    expect(notice).toContain(`Stopped the paper run on ${WHERE}, but the revision you picked didn't start`);
    expect(notice).toContain("Left in place when you stopped this run: 12.5 SUI, stop at 1.20. The strategy keeps managing exits on paper ticks until this position is sold.");
    expect(notice).toContain(`Starting a new revision on ${WHERE} transfers exit management to that revision.`);
    // The panel still shows ETH, which runs on.
    expect(textOf(screen.getByTestId("paper-status-pack"))).toBe("eth-breakout on coinbase ETH-USD");
  });

  it("explains who manages exits when the start's outcome is unknown", async () => {
    const e = engine(RUNNING);
    e.client.arm.mockRejectedValueOnce(new PaperCommandRefusalError("http_error", "paper.arm failed: 502"));
    renderPanel(e);
    await showDiff();

    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));

    const notice = await screen.findByTestId("paper-arm-replace-not-started");
    expect(textOf(within(notice).getByTestId("paper-arm-replace-not-started-text"))).toBe(
      `Stopped the paper run on ${WHERE}, but whether the revision you picked started is unknown. ` +
        "Refresh status to see the server state before retrying. " +
        `If it didn't start, the original strategy keeps managing exits on paper ticks for any position on ${WHERE}. ` +
        `Starting a new revision on ${WHERE} transfers exit management to that revision.`,
    );
    expect(closedDetail(notice)).toContain("paper.arm failed: 502");
  });

  it("clears that notice on the next confirmed start", async () => {
    const e = engine(RUNNING);
    e.client.arm.mockResolvedValueOnce(refused("minimum_not_met", "cap cannot meet the pair minimum"));
    renderPanel(e);
    await showDiff();
    fireEvent.click(screen.getByTestId("paper-arm-diff-confirm"));
    await screen.findByTestId("paper-arm-replace-not-started");
    await waitFor(() => expect(screen.queryByTestId("paper-status-pack")).toBeNull());

    // Nothing runs there now: a plain start goes out and is confirmed.
    fireEvent.click(await readySubmit());

    await waitFor(() => expect(e.client.arm).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByTestId("paper-arm-replace-not-started")).toBeNull());
  });
});

describe("another strategy running on the market", () => {
  it("says another strategy is armed there and sends nothing", async () => {
    const e = engine({ ...RUNNING, id: "other-strategy" });
    renderPanel(e);

    fireEvent.click(await readySubmit());

    expect(textOf(await screen.findByTestId("paper-arm-error"))).toBe(
      `Another strategy (other-strategy) is already armed on ${WHERE}. Stop it first to start this one there.`,
    );
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(e.client.arm).not.toHaveBeenCalled();
    expect(e.client.disarm).not.toHaveBeenCalled();
  });

  it("treats an armed pack without an id as another strategy", async () => {
    const { id: _id, ...anonymous } = RUNNING;
    const e = engine(anonymous);
    renderPanel(e);

    fireEvent.click(await readySubmit());

    expect(textOf(await screen.findByTestId("paper-arm-error"))).toBe(
      `Another strategy is already armed on ${WHERE}. Stop it first to start this one there.`,
    );
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(e.client.disarm).not.toHaveBeenCalled();
  });
});

describe("armed bytes that can't be read", () => {
  it("says so plainly, keeps the raw text under a closed Details, guesses no diff, and never stops the running arm", async () => {
    const e = engine(RUNNING);
    e.client.exportPaperPack.mockRejectedValueOnce(
      new PaperCommandRefusalError("network_failure", "paper.export failed: 503"),
    );
    renderPanel(e);

    fireEvent.click(await readySubmit());

    const note = await screen.findByTestId("paper-arm-diff-unreadable");
    const body = textOf(within(note).getByTestId("paper-arm-diff-unreadable-text"));
    expect(body).toBe(
      `Couldn't read what runs on ${WHERE}, so no comparison is shown. ` +
        `Starting doesn't stop anything: if a paper run trades ${WHERE}, the start is refused.`,
    );
    expect(body).not.toContain("paper.export");
    expect(closedDetail(note)).toContain("paper.export failed: 503");
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    // A plain start may still go out; the engine refuses it while a pack is armed.
    await waitFor(() => expect(e.client.arm).toHaveBeenCalledTimes(1));
    expect(textOf(await screen.findByTestId("paper-arm-error"))).toContain("exceed account cash");
    expect(e.client.disarm).not.toHaveBeenCalled();
  });

  it("treats armed bytes that aren't JSON as unreadable", async () => {
    const e = engine(RUNNING);
    e.client.exportPaperPack.mockResolvedValueOnce({ filename: "sma-cross", bytes: "{not json" });
    renderPanel(e);

    fireEvent.click(await readySubmit());

    const note = await screen.findByTestId("paper-arm-diff-unreadable");
    expect(textOf(within(note).getByTestId("paper-arm-diff-unreadable-text"))).toContain(
      `Couldn't read what runs on ${WHERE}, so no comparison is shown.`,
    );
    expect(closedDetail(note)).toContain("its pack isn't readable JSON");
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(e.client.disarm).not.toHaveBeenCalled();
  });

  it("says so when the picked revision can't be read", async () => {
    const e = engine(RUNNING);
    e.reader.getJson.mockRejectedValueOnce(new Error("library open failed: 500"));
    renderPanel(e);

    fireEvent.click(await readySubmit());

    const note = await screen.findByTestId("paper-arm-diff-unreadable");
    expect(textOf(within(note).getByTestId("paper-arm-diff-unreadable-text"))).toContain(
      "Couldn't read the revision you picked, so no comparison is shown.",
    );
    expect(closedDetail(note)).toContain("library open failed: 500");
    expect(screen.queryByTestId("paper-arm-diff")).toBeNull();
    expect(e.client.disarm).not.toHaveBeenCalled();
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
      armedPackId: "other-strategy",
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
