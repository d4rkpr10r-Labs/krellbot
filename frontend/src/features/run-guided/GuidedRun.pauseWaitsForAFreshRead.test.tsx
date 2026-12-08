/**
 * Guided's Pause new buys waits for a fresh read of the run before it can
 * go out again (M41.11, the owner's review of the watch step's Pause).
 *
 * The control is disabled while a pause is in flight, after the engine
 * confirms one, while its outcome is unknown, and while Check the run's
 * read is out. It comes back only when a status read sent after the
 * confirmation (or after Check the run) answers for this market and says
 * new buys are on. A read that fails, or that names another market, never
 * brings it back; after a failed check, Check the run is offered again.
 * Nothing is ever sent again on its own: every test counts the pause
 * requests.
 *
 * Every client here is an in-memory vi.fn() fake, and each status read is
 * held until the test answers it; no engine state is touched.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  FleetArmedDeployment,
  FleetArmedView,
  PaperArmDraftSummary,
  PaperCommandResult,
  PaperStatus,
  PaperStatusSelect,
} from "../paper/client";
import type { PaperHealth } from "../paper/paperHealth";
import type { PolicyRead } from "../settings/userPolicyClient";
import { GuidedRun, type GuidedPaperClient, type GuidedRunProps } from "./GuidedRun";

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const DRAFT: PaperArmDraftSummary = {
  revision_id: "rev-starter",
  strategy_id: "starter",
  state: "validated",
  runnable: true,
  label: "Dual MA crossover (educational example)",
  pair: "SUIUSD",
  markets: [{ venue: "kraken", pair: "SUIUSD" }],
  timeframe: "1h",
};

const ROW: FleetArmedDeployment = {
  venue: "kraken",
  pair: "SUIUSD",
  mode: "paper",
  pack_id: "starter-dual-ma-crossover",
  entries_paused: false,
  last_tick_ts_ms: null,
  last_tick_result: "no tick yet",
  last_refusal_code: null,
  detail_href: "/?view=workstation&venue=kraken&pair=SUIUSD",
};

const FLEET: FleetArmedView = { schema_version: "1", armed: true, armed_count: 1, deployments: [ROW] };

function status(over: Partial<PaperStatus> = {}): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    entries_paused: false,
    mode: "paper",
    pack_id: "starter-dual-ma-crossover",
    armed_count: 1,
    ...over,
  };
}

const ALLOWED: PolicyRead = {
  ok: true,
  invalid: null,
  digest: "d1",
  policy: {
    schema_version: "2",
    allow_paper_arm: true,
    allow_live: false,
    allow_key_export: false,
    agents: {
      allowed_venues: null,
      allowed_pairs: null,
      max_paper_balance: "5000",
      max_risk_cap_pct: "100",
      require_daily_loss_limit: false,
      max_agent_arms: 3,
      krell_allow_pause_resume: true,
      krell_allow_disarm: true,
      mcp_allow_pause_resume: false,
      mcp_allow_disarm: false,
      token_budget_per_conversation: 250000,
      token_budget_per_month: 2500000,
    },
  },
};

const PAUSED_OK: PaperCommandResult = {
  schema_version: "1",
  code: "entries_paused",
  ok: true,
  message: "entries paused: kraken SUIUSD",
  effect: "changed",
};

/** One status read, held until the test answers it. */
type HeldRead = {
  select: PaperStatusSelect;
  resolve(value: PaperStatus): void;
  reject(reason: unknown): void;
};

type Fakes = {
  listOwnedDrafts: ReturnType<typeof vi.fn>;
  listFleet: ReturnType<typeof vi.fn>;
  arm: ReturnType<typeof vi.fn>;
  getStatus: ReturnType<typeof vi.fn>;
  pauseEntries: ReturnType<typeof vi.fn>;
  getHealth?: ReturnType<typeof vi.fn>;
};

/**
 * One paper run going on kraken SUIUSD; its status reads wait for the test.
 * Like the shell's client it can arm, so the watch offers Start another
 * paper run (never pressed through to an arm here).
 */
function engine(): { client: GuidedPaperClient; fakes: Fakes; reads: HeldRead[] } {
  const reads: HeldRead[] = [];
  const fakes: Fakes = {
    listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
    listFleet: vi.fn(async () => FLEET),
    arm: vi.fn(),
    getStatus: vi.fn(
      (select: PaperStatusSelect) =>
        new Promise<PaperStatus>((resolve, reject) => {
          reads.push({ select, resolve, reject });
        }),
    ),
    pauseEntries: vi.fn(),
  };
  return { client: fakes as unknown as GuidedPaperClient, fakes, reads };
}

function health(lastCheck: number): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    pack_id: "starter-dual-ma-crossover",
    state: "waiting",
    failure_code: null,
    last_check: lastCheck,
    last_success: null,
    scheduler_installed: true,
    scheduler_enabled: true,
    scheduler_error: false,
  };
}

function props(client: GuidedPaperClient, over: Partial<GuidedRunProps> = {}): GuidedRunProps {
  return {
    paperClient: client,
    packsClient: { listInstalled: vi.fn().mockResolvedValue([]) },
    libraryClient: {
      getJson: vi.fn(async (revisionId: string) => ({
        revision_id: revisionId,
        state: "validated" as const,
        bytes: JSON.stringify({ id: "starter-dual-ma-crossover", risk: { max_account_pct: 25 } }),
      })),
    },
    loadPolicy: vi.fn().mockResolvedValue(ALLOWED),
    loadTimeframe: vi.fn().mockResolvedValue("1h"),
    onOpenStrategies: vi.fn(),
    onAskKrell: vi.fn(),
    onOpenAgentLimits: vi.fn(),
    onWatchInAdvanced: vi.fn(),
    onOpenRehearsal: vi.fn(),
    ...over,
  };
}

/** Let every answered read land, under fake timers. */
async function settle(ms = 0): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function answer(read: HeldRead | undefined, value: PaperStatus): Promise<void> {
  expect(read).toBeDefined();
  read?.resolve(value);
  await settle();
}

async function fail(read: HeldRead | undefined, reason: Error): Promise<void> {
  expect(read).toBeDefined();
  read?.reject(reason);
  await settle();
}

function watch(): HTMLElement {
  return screen.getByTestId("run-guided-running");
}

function pauseButton(): HTMLButtonElement {
  return within(watch()).getByRole("button", { name: /^(Pause new buys|Pausing…)$/ }) as HTMLButtonElement;
}

/** Press Pause the way a person would; a disabled button takes no click. */
async function pressPause(): Promise<void> {
  fireEvent.click(pauseButton());
  await settle();
}

function entries(): string {
  return screen.getByTestId("run-guided-watch-entries").textContent ?? "";
}

function outcome(): string | null {
  return screen.queryByTestId("run-guided-pause-outcome")?.textContent ?? null;
}

const MARKET = { venue: "kraken", pair: "SUIUSD" };

/** The watch step is open, and its first status read has said new buys are on. */
async function watching(
  client: GuidedPaperClient,
  reads: HeldRead[],
  over: Partial<GuidedRunProps> = {},
): Promise<void> {
  render(<GuidedRun {...props(client, over)} />);
  await settle();
  expect(reads).toHaveLength(1);
  await answer(reads[0], status());
  expect(entries()).toContain("On");
  expect(pauseButton().disabled).toBe(false);
}

const UNKNOWN =
  "Pause new buys outcome unknown: connection reset. Check the run to see whether new buys are paused before you press it again.";

/** A pause whose reply never came: its outcome is unknown. */
async function unknownOutcome(fakes: Fakes): Promise<void> {
  fakes.pauseEntries.mockRejectedValue(new Error("connection reset"));
  await pressPause();
  expect(outcome()).toBe(UNKNOWN);
  expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
}

/** Leave the watch for step 1 of a new run, and come back: the run's facts are read anew. */
async function startAnotherAndBack(between: () => Promise<void> = async () => undefined): Promise<void> {
  fireEvent.click(within(watch()).getByRole("button", { name: "Start another paper run" }));
  await settle();
  expect(screen.queryByTestId("run-guided-running")).toBeNull();
  await between();
  fireEvent.click(screen.getByRole("button", { name: "Back to your runs" }));
  await settle();
  expect(screen.getByTestId("run-guided-running")).toBeDefined();
}

/** A pause request held until the test answers it. */
function heldPause(fakes: Fakes): { reply(result: PaperCommandResult): Promise<void> } {
  let resolve: (result: PaperCommandResult) => void = () => undefined;
  fakes.pauseEntries.mockImplementation(
    () =>
      new Promise<PaperCommandResult>((done) => {
        resolve = done;
      }),
  );
  return {
    async reply(result) {
      await act(async () => {
        resolve(result);
        await vi.advanceTimersByTimeAsync(0);
      });
    },
  };
}

function checkButton(): HTMLButtonElement {
  return within(watch()).getByRole("button", { name: "Check the run" }) as HTMLButtonElement;
}

describe("before the watch's first status read answers", () => {
  it("can't be pressed, though the runs row says new buys are on", async () => {
    const { client, fakes, reads } = engine();
    fakes.pauseEntries.mockResolvedValue(PAUSED_OK);
    render(<GuidedRun {...props(client)} />);
    await settle();
    expect(reads).toHaveLength(1);
    expect(entries()).toContain("On");

    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).not.toHaveBeenCalled();

    await answer(reads[0], status({ entries_paused: false }));
    expect(pauseButton().disabled).toBe(false);
  });
});

describe("after the engine confirms a pause", () => {
  it("stays disabled while the read after it is out and the facts still say On, and comes back only when a later read says new buys are on", async () => {
    const { client, fakes, reads } = engine();
    const lastCheck = { value: 100 };
    fakes.getHealth = vi.fn(async () => health(lastCheck.value));
    await watching(client, reads);
    fakes.pauseEntries.mockResolvedValue(PAUSED_OK);

    await pressPause();

    expect(outcome()).toBe("New buys paused.");
    // The read after the confirmation hasn't answered: the facts are the
    // earlier read's, which said On.
    expect(reads).toHaveLength(2);
    expect(entries()).toContain("On");
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);

    // The read sent after the confirmation says paused: still disabled.
    expect(reads[1]?.select).toEqual(MARKET);
    await answer(reads[1], status({ entries_paused: true }));
    expect(entries()).toContain("Paused.");
    expect(outcome()).toBe("New buys paused.");
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);

    // New buys are resumed elsewhere; the next market check reads the run
    // again, and that read says they are on.
    lastCheck.value = 200;
    await settle(30_000);
    expect(reads).toHaveLength(3);
    expect(pauseButton().disabled).toBe(true);
    await answer(reads[2], status({ entries_paused: false }));
    expect(entries()).toContain("On");
    expect(outcome()).toBeNull();
    expect(pauseButton().disabled).toBe(false);
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("isn't brought back by a read sent before the confirmation that answers after it, saying On", async () => {
    const { client, fakes, reads } = engine();
    const lastCheck = { value: 100 };
    fakes.getHealth = vi.fn(async () => health(lastCheck.value));
    await watching(client, reads);
    // A market check sends a read that is still out when Pause is pressed.
    lastCheck.value = 200;
    await settle(30_000);
    expect(reads).toHaveLength(2);
    expect(pauseButton().disabled).toBe(false);
    fakes.pauseEntries.mockResolvedValue(PAUSED_OK);

    await pressPause();
    expect(outcome()).toBe("New buys paused.");
    expect(reads).toHaveLength(3);

    await answer(reads[1], status({ entries_paused: false }));
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("stays disabled when the read after it fails", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    fakes.pauseEntries.mockResolvedValue(PAUSED_OK);

    await pressPause();
    await fail(reads[1], new Error("paper status failed: 503"));

    expect(outcome()).toBe("New buys paused.");
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });
});

describe("after a pause whose reply never came", () => {
  it("stays disabled, and Check the run's read is sent once and brings it back when it says new buys are on", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    await unknownOutcome(fakes);

    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);

    fireEvent.click(checkButton());
    await settle();
    expect(reads).toHaveLength(2);
    expect(reads[1]?.select).toEqual(MARKET);

    // While the check's read is out, a status note says so, Pause stays
    // disabled and the check can't be sent again.
    expect(pauseButton().disabled).toBe(true);
    const note = screen.getByTestId("run-guided-pause-checking");
    expect(note.getAttribute("role")).toBe("status");
    expect(note.textContent).toBe("Checking the run…");
    expect(outcome()).toBeNull();
    expect(checkButton().disabled).toBe(true);
    fireEvent.click(checkButton());
    await settle();
    expect(reads).toHaveLength(2);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);

    await answer(reads[1], status({ entries_paused: false }));
    expect(entries()).toContain("On");
    expect(outcome()).toBeNull();
    expect(screen.queryByTestId("run-guided-pause-checking")).toBeNull();
    expect(within(watch()).queryByRole("button", { name: /^Check/ })).toBeNull();
    expect(pauseButton().disabled).toBe(false);
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("stays disabled when Check the run's read says new buys are paused", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    await unknownOutcome(fakes);

    fireEvent.click(checkButton());
    await settle();
    expect(pauseButton().disabled).toBe(true);

    await answer(reads[1], status({ entries_paused: true }));
    expect(entries()).toContain("Paused.");
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("offers Check the run again, still disabled, when the check's read fails", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    await unknownOutcome(fakes);

    fireEvent.click(checkButton());
    await settle();
    await fail(reads[1], new Error("paper status failed: 503"));

    const note = screen.getByTestId("run-guided-pause-outcome");
    expect(note.getAttribute("role")).toBe("alert");
    expect(note.textContent).toBe(
      "Pause new buys outcome unknown: paper status failed: 503. Check the run to see whether new buys are paused before you press it again.",
    );
    expect(checkButton().disabled).toBe(false);
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);

    // A second check whose read answers settles it.
    fireEvent.click(checkButton());
    await settle();
    expect(reads).toHaveLength(3);
    await answer(reads[2], status({ entries_paused: false }));
    expect(pauseButton().disabled).toBe(false);
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });
});

describe("a check whose read says the run is no longer armed", () => {
  it("says so, keeps Pause disabled and offers Check the run again", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    await unknownOutcome(fakes);

    fireEvent.click(checkButton());
    await settle();
    await answer(reads[1], { schema_version: "1", armed: false, venue: "kraken", pair: "SUIUSD" });

    expect(outcome()).toBe(
      "Pause new buys outcome unknown: the status read says no run is armed on kraken SUIUSD. Check the run to see whether new buys are paused before you press it again.",
    );
    expect(checkButton().disabled).toBe(false);
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });
});

describe("a read for another market", () => {
  it("never brings Pause back after a confirmed pause", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    fakes.pauseEntries.mockResolvedValue(PAUSED_OK);

    await pressPause();
    await answer(reads[1], status({ pair: "BTCUSD", entries_paused: false }));

    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("never brings Pause back after a check, and offers Check the run again", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    await unknownOutcome(fakes);

    fireEvent.click(checkButton());
    await settle();
    await answer(reads[1], status({ pair: "BTCUSD", entries_paused: false }));

    expect(outcome()).toContain("Pause new buys outcome unknown:");
    expect(checkButton().disabled).toBe(false);
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });
});

describe("a status read that fails after one said new buys are paused", () => {
  it("doesn't bring Pause back from the runs row", async () => {
    const { client, fakes, reads } = engine();
    const lastCheck = { value: 100 };
    fakes.getHealth = vi.fn(async () => health(lastCheck.value));
    await watching(client, reads);
    await unknownOutcome(fakes);
    fireEvent.click(checkButton());
    await settle();
    await answer(reads[1], status({ entries_paused: true }));
    expect(pauseButton().disabled).toBe(true);

    // The next market check's read fails; the runs row still says new buys are on.
    lastCheck.value = 200;
    await settle(30_000);
    await fail(reads[2], new Error("paper status failed: 503"));

    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });
});

describe("once an outcome settles", () => {
  it("sends one more request on a press after a refusal", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    // The engine's busy refusal: it changed nothing.
    fakes.pauseEntries.mockResolvedValueOnce({
      schema_version: "1",
      code: "invalid_request",
      ok: false,
      message: "another paper command is updating config",
    } satisfies PaperCommandResult);
    await pressPause();
    expect(outcome()).toBe("another paper command is updating config");
    expect(pauseButton().disabled).toBe(false);

    fakes.pauseEntries.mockResolvedValueOnce(PAUSED_OK);
    await pressPause();

    expect(fakes.pauseEntries).toHaveBeenCalledTimes(2);
    expect(fakes.pauseEntries).toHaveBeenLastCalledWith("kraken", "SUIUSD");
    expect(outcome()).toBe("New buys paused.");
  });

  it("sends one more request on a press after Check the run's read says new buys are on", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    await unknownOutcome(fakes);
    fireEvent.click(checkButton());
    await settle();
    await answer(reads[1], status({ entries_paused: false }));
    expect(pauseButton().disabled).toBe(false);

    fakes.pauseEntries.mockResolvedValueOnce(PAUSED_OK);
    await pressPause();

    expect(fakes.pauseEntries).toHaveBeenCalledTimes(2);
    expect(fakes.pauseEntries).toHaveBeenLastCalledWith("kraken", "SUIUSD");
    expect(outcome()).toBe("New buys paused.");
  });
});

describe("leaving the watch for Start another paper run and coming back", () => {
  // The watch's facts mount anew on the way back, with only the runs row
  // (which still says new buys are on) until their first status read answers.
  it("keeps an unknown outcome: Pause stays disabled and Check the run is offered", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    await unknownOutcome(fakes);

    await startAnotherAndBack();

    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
    expect(reads).toHaveLength(2);
    expect(entries()).toContain("On");
    expect(outcome()).toBe(UNKNOWN);
    expect(pauseButton().disabled).toBe(true);

    // The new mount's own read is not a check: the outcome stays unknown.
    await answer(reads[1], status({ entries_paused: false }));
    expect(outcome()).toBe(UNKNOWN);
    expect(checkButton().disabled).toBe(false);
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("keeps a confirmed pause: Pause stays disabled until a read after it says new buys are on", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    fakes.pauseEntries.mockResolvedValue(PAUSED_OK);
    await pressPause();
    expect(outcome()).toBe("New buys paused.");

    await startAnotherAndBack();

    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
    const remountRead = reads.at(-1);
    expect(remountRead?.select).toEqual(MARKET);
    expect(entries()).toContain("On");
    expect(outcome()).toBe("New buys paused.");
    expect(pauseButton().disabled).toBe(true);

    await answer(remountRead, status({ entries_paused: true }));
    expect(outcome()).toBe("New buys paused.");
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("keeps a pause in flight: still Pausing…, never sent twice, and its reply lands", async () => {
    const { client, fakes, reads } = engine();
    await watching(client, reads);
    const held = heldPause(fakes);
    await pressPause();
    expect(pauseButton().textContent).toBe("Pausing…");

    await startAnotherAndBack();

    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
    expect(pauseButton().textContent).toBe("Pausing…");
    expect(pauseButton().disabled).toBe(true);
    // The new mount's read says On; the request is still unanswered.
    await answer(reads.at(-1), status({ entries_paused: false }));
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);

    await held.reply(PAUSED_OK);
    expect(outcome()).toBe("New buys paused.");
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });

  it("records a reply that lands while the watch is away, and tells the shell once", async () => {
    const { client, fakes, reads } = engine();
    const onStatusMutated = vi.fn();
    await watching(client, reads, { onStatusMutated });
    const held = heldPause(fakes);
    await pressPause();

    await startAnotherAndBack(async () => {
      await held.reply(PAUSED_OK);
    });

    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
    expect(onStatusMutated).toHaveBeenCalledTimes(1);
    expect(outcome()).toBe("New buys paused.");
    expect(pauseButton().disabled).toBe(true);
    await answer(reads.at(-1), status({ entries_paused: true }));
    expect(pauseButton().disabled).toBe(true);
    await pressPause();
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
  });
});

describe("without a status read to check it by", () => {
  it("isn't offered", async () => {
    const { fakes } = engine();
    const { getStatus: _unused, ...noStatus } = fakes;
    void _unused;
    render(<GuidedRun {...props(noStatus as unknown as GuidedPaperClient)} />);
    await settle();
    expect(screen.getByTestId("run-guided-running")).toBeDefined();
    expect(screen.queryByRole("button", { name: "Pause new buys" })).toBeNull();
  });
});
