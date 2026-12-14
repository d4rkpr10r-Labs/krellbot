/**
 * Pause new buys on Guided's watch step (M41 "Run's controls where a person
 * looks"). The watch step shows one run's Pause new buys as a secondary
 * action, with the semantics the Advanced status panel has today:
 *
 * - the same request (`PaperClient.pauseEntries`, `paper.pause_entries` for the
 *   watched venue and pair), sent once per press and never while one is in
 *   flight;
 * - only an engine answer of `ok: true` confirms it, and the run's facts are
 *   read again after it;
 * - a refusal shows the engine's own message;
 * - a request that throws is an unknown outcome: it is never sent again on
 *   its own, and the person can read the run's status before pressing again.
 *
 * Every client here is an in-memory vi.fn() fake; no engine state is touched.
 */
import { Profiler } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  FleetArmedDeployment,
  FleetArmedView,
  PaperArmDraftSummary,
  PaperCommandResult,
  PaperStatus,
} from "../paper/client";
import type { PaperHealth } from "../paper/paperHealth";
import { PAUSE_NEW_BUYS_DISCLOSURE } from "../paper/stopRunDisclosure";
import type { PolicyRead } from "../settings/userPolicyClient";
import { GuidedRun, type GuidedPaperClient, type GuidedRunProps } from "./GuidedRun";

afterEach(() => {
  cleanup();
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

function fleetRow(over: Partial<FleetArmedDeployment> = {}): FleetArmedDeployment {
  return {
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    pack_id: "starter-dual-ma-crossover",
    entries_paused: false,
    last_tick_ts_ms: null,
    last_tick_result: "no tick yet",
    last_refusal_code: null,
    detail_href: "/?view=workstation&venue=kraken&pair=SUIUSD",
    ...over,
  };
}

function fleet(rows: FleetArmedDeployment[]): FleetArmedView {
  return { schema_version: "1", armed: rows.length > 0, armed_count: rows.length, deployments: rows };
}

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

type Fakes = {
  listOwnedDrafts: ReturnType<typeof vi.fn>;
  listFleet: ReturnType<typeof vi.fn>;
  getStatus: ReturnType<typeof vi.fn>;
  pauseEntries: ReturnType<typeof vi.fn>;
};

/** One paper run going on kraken SUIUSD, with new buys on until a confirmed pause. */
function engine(rows: FleetArmedDeployment[] = [fleetRow()]): { client: GuidedPaperClient; fakes: Fakes } {
  const paused = { value: false };
  const fakes: Fakes = {
    listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
    listFleet: vi.fn(async () => fleet(rows)),
    getStatus: vi.fn(async () => status({ entries_paused: paused.value })),
    pauseEntries: vi.fn(async (): Promise<PaperCommandResult> => {
      paused.value = true;
      return PAUSED_OK;
    }),
  };
  return { client: fakes as unknown as GuidedPaperClient, fakes };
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

function describedText(control: HTMLElement): string {
  return (control.getAttribute("aria-describedby") ?? "")
    .split(/\s+/)
    .filter(Boolean)
    .map((id) => document.getElementById(id)?.textContent ?? "")
    .join(" ");
}

/** The M41.6 primary pill selector (shell.css): a filled pill marks the one go button. */
const PRIMARY_BUTTON = 'button[class*="--primary"], button[class*="__primary"]';

async function pauseButton(): Promise<HTMLElement> {
  const watch = await screen.findByTestId("run-guided-running");
  // The run's facts have been read once, so a later read is the pause's.
  await waitFor(() => {
    expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain("On");
  });
  return within(watch).getByRole("button", { name: "Pause new buys" });
}

describe("Pause new buys on the watch step", () => {
  it("is a secondary action beside the run, and says what pausing does", async () => {
    const { client } = engine();
    render(<GuidedRun {...props(client)} />);
    const pause = await pauseButton();
    expect(pause.matches(PRIMARY_BUTTON)).toBe(false);
    expect(pause.hasAttribute("disabled")).toBe(false);
    expect(describedText(pause)).toContain(PAUSE_NEW_BUYS_DISCLOSURE);
    expect(screen.getByTestId("run-guided-running").textContent).toContain(PAUSE_NEW_BUYS_DISCLOSURE);
  });

  it("sends the same pause request Advanced sends for the watched market, then reads the run again", async () => {
    const { client, fakes } = engine();
    render(<GuidedRun {...props(client)} />);
    const pause = await pauseButton();
    const statusReads = fakes.getStatus.mock.calls.length;

    fireEvent.click(pause);

    await waitFor(() => {
      expect(screen.getByTestId("run-guided-pause-outcome").textContent).toBe("New buys paused.");
    });
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
    expect(fakes.pauseEntries).toHaveBeenCalledWith("kraken", "SUIUSD");
    expect(screen.getByTestId("run-guided-pause-outcome").getAttribute("role")).toBe("status");
    // Confirmed by the engine: the run's own status is read again and says so.
    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain("Paused.");
    });
    expect(fakes.getStatus.mock.calls.length).toBeGreaterThan(statusReads);
    expect(fakes.getStatus).toHaveBeenLastCalledWith({ venue: "kraken", pair: "SUIUSD" });
  });

  it("says Pausing… and takes no second press while the request is in flight", async () => {
    const { client, fakes } = engine();
    // The engine's own pause, held until the test answers: answering records it.
    const record = fakes.pauseEntries.getMockImplementation() as (() => Promise<PaperCommandResult>) | undefined;
    let answer: (result: PaperCommandResult) => void = () => undefined;
    fakes.pauseEntries.mockImplementation(
      () =>
        new Promise<PaperCommandResult>((resolve) => {
          answer = (result) => {
            void record?.();
            resolve(result);
          };
        }),
    );
    render(<GuidedRun {...props(client)} />);
    const pause = await pauseButton();

    fireEvent.click(pause);
    expect(pause.textContent).toBe("Pausing…");
    expect(pause.hasAttribute("disabled")).toBe(true);
    fireEvent.click(pause);
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);

    await act(async () => {
      answer(PAUSED_OK);
    });
    expect(screen.getByTestId("run-guided-pause-outcome").textContent).toBe("New buys paused.");
  });

  it("shows the engine's own refusal and confirms nothing", async () => {
    const { client, fakes } = engine();
    fakes.pauseEntries.mockResolvedValue({
      schema_version: "1",
      code: "not_armed",
      ok: false,
      message: "no paper run is armed for kraken SUIUSD",
    } satisfies PaperCommandResult);
    render(<GuidedRun {...props(client)} />);
    const pause = await pauseButton();

    fireEvent.click(pause);

    const outcome = await screen.findByTestId("run-guided-pause-outcome");
    expect(outcome.textContent).toBe("no paper run is armed for kraken SUIUSD");
    expect(outcome.getAttribute("role")).toBe("alert");
    expect(screen.queryByText("New buys paused.")).toBeNull();
    expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain("On");
    expect(pause.hasAttribute("disabled")).toBe(false);
  });

  it("an answer without ok: true is not a pause", async () => {
    const { client, fakes } = engine();
    fakes.pauseEntries.mockResolvedValue({ schema_version: "1", code: "entries_paused" } as PaperCommandResult);
    render(<GuidedRun {...props(client)} />);
    fireEvent.click(await pauseButton());

    const outcome = await screen.findByTestId("run-guided-pause-outcome");
    expect(outcome.getAttribute("role")).toBe("alert");
    expect(outcome.textContent).toBe("Pause new buys refused");
    expect(screen.queryByText("New buys paused.")).toBeNull();
  });

  it("never sends a pause again on its own when the outcome is unknown, and Check the run only reads the status", async () => {
    const { client, fakes } = engine();
    fakes.pauseEntries.mockRejectedValue(new Error("connection reset"));
    render(<GuidedRun {...props(client)} />);
    const pause = await pauseButton();

    fireEvent.click(pause);

    const outcome = await screen.findByTestId("run-guided-pause-outcome");
    expect(outcome.getAttribute("role")).toBe("alert");
    expect(outcome.textContent).toBe(
      "Pause new buys outcome unknown: connection reset. Check the run to see whether new buys are paused before you press it again.",
    );
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);

    const statusReads = fakes.getStatus.mock.calls.length;
    fireEvent.click(within(screen.getByTestId("run-guided-running")).getByRole("button", { name: "Check the run" }));
    await waitFor(() => {
      expect(fakes.getStatus.mock.calls.length).toBeGreaterThan(statusReads);
    });
    expect(fakes.getStatus).toHaveBeenLastCalledWith({ venue: "kraken", pair: "SUIUSD" });
    expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("run-guided-pause-outcome")).toBeNull();
  });

  it("can't be pressed while the engine reads new buys as already paused", async () => {
    const { client, fakes } = engine([fleetRow({ entries_paused: true })]);
    fakes.getStatus.mockResolvedValue(status({ entries_paused: true }));
    render(<GuidedRun {...props(client)} />);
    const watch = await screen.findByTestId("run-guided-running");
    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain("Paused.");
    });
    expect(within(watch).getByRole("button", { name: "Pause new buys" }).hasAttribute("disabled")).toBe(true);
  });

  it("is not offered without a pause request to send, or without one market to send it for", async () => {
    // A client without pauseEntries.
    const bare = engine();
    const { pauseEntries: _unused, ...rest } = bare.fakes;
    void _unused;
    render(<GuidedRun {...props(rest as unknown as GuidedPaperClient)} />);
    await screen.findByTestId("run-guided-running");
    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain("On");
    });
    expect(screen.queryByRole("button", { name: "Pause new buys" })).toBeNull();
    cleanup();

    // Only the shell's count: no market is known.
    render(
      <GuidedRun
        {...props({ listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]) } as GuidedPaperClient, {
          armedRunCount: 1,
        })}
      />,
    );
    await screen.findByTestId("run-guided-running");
    expect(screen.queryByRole("button", { name: "Pause new buys" })).toBeNull();
    cleanup();

    // Several runs: each is listed and opens in Advanced.
    const several = engine([
      fleetRow(),
      fleetRow({ venue: "coinbase", pair: "BTC-USD", detail_href: "/?view=workstation&venue=coinbase&pair=BTC-USD" }),
    ]);
    render(<GuidedRun {...props(several.client)} />);
    await screen.findByTestId("run-guided-runs");
    expect(screen.queryByRole("button", { name: "Pause new buys" })).toBeNull();
  });
});

/** Let every pending read answer, under fake timers. */
async function settle(ms = 0): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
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

describe("Pause new buys only for a paper run", () => {
  // Advanced offers its controls only when the status read says paper
  // (`status.mode === "paper"`): a stale runs list must not bring Pause
  // back for a run the engine reads as live, or whose mode no read names.
  async function afterTheStatusRead(fakes: Fakes): Promise<void> {
    await screen.findByTestId("run-guided-running");
    await waitFor(() => {
      expect(fakes.getStatus).toHaveBeenCalled();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
  }

  it("is not offered when the run's status read says live, even while the runs list still says paper", async () => {
    const { client, fakes } = engine([fleetRow({ mode: "paper" })]);
    fakes.getStatus.mockResolvedValue(status({ mode: "live" }));
    render(<GuidedRun {...props(client)} />);
    await afterTheStatusRead(fakes);
    expect(screen.queryByRole("button", { name: "Pause new buys" })).toBeNull();
    expect(fakes.pauseEntries).not.toHaveBeenCalled();
  });

  // Guided lists only the runs the runs read says are paper, so a run with
  // no mode named anywhere is one this screen has just armed: no runs read
  // lists it yet, and its status read is all there is.
  function armingEngine(statusAfterArm: PaperStatus): { client: GuidedPaperClient; fakes: Fakes } {
    const armed = { value: false };
    const fakes = {
      listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
      // The first read lists nothing; the read after the arm hasn't answered yet.
      listFleet: vi
        .fn()
        .mockResolvedValueOnce(fleet([]))
        .mockImplementation(() => new Promise<FleetArmedView>(() => undefined)),
      arm: vi.fn(async (): Promise<PaperCommandResult> => {
        armed.value = true;
        return { schema_version: "1", code: "armed", ok: true, message: "armed" };
      }),
      getStatus: vi.fn(async () => (armed.value ? statusAfterArm : { schema_version: "1", armed: false })),
      pauseEntries: vi.fn(),
    };
    return { client: fakes as unknown as GuidedPaperClient, fakes };
  }

  async function armFromReview(): Promise<void> {
    const option = await screen.findByTestId("run-guided-strategy-rev-starter");
    fireEvent.click(within(option).getByRole("radio"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    await waitFor(() => {
      expect((screen.getByTestId("run-guided-arm") as HTMLButtonElement).disabled).toBe(false);
    });
    await act(async () => {
      fireEvent.click(screen.getByTestId("run-guided-arm"));
    });
  }

  it("is offered just after an arm, before any runs read lists the run, when its status read says paper", async () => {
    const { client, fakes } = armingEngine(status());
    render(<GuidedRun {...props(client)} />);
    await armFromReview();
    await afterTheStatusRead(fakes);
    expect(within(screen.getByTestId("run-guided-running")).getByRole("button", { name: "Pause new buys" })).toBeDefined();
  });

  it("is not offered just after an arm when the run's status read names no mode", async () => {
    const { mode: _mode, ...noMode } = status();
    void _mode;
    const { client, fakes } = armingEngine(noMode);
    render(<GuidedRun {...props(client)} />);
    await armFromReview();
    await afterTheStatusRead(fakes);
    expect(screen.queryByRole("button", { name: "Pause new buys" })).toBeNull();
    expect(fakes.pauseEntries).not.toHaveBeenCalled();
  });
});

describe("after a confirmed pause", () => {
  it("stops saying New buys paused. once a later read says new buys are on again", async () => {
    vi.useFakeTimers();
    try {
      const { client, fakes } = engine();
      let lastCheck = 100;
      const getHealth = vi.fn(async () => health(lastCheck));
      render(<GuidedRun {...props({ ...client, getHealth } as GuidedPaperClient)} />);
      await settle();
      const watch = screen.getByTestId("run-guided-running");
      expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain("On");

      fireEvent.click(within(watch).getByRole("button", { name: "Pause new buys" }));
      await settle();
      // The read after the confirmation says paused: the outcome stays.
      expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain("Paused.");
      expect(screen.getByTestId("run-guided-pause-outcome").textContent).toBe("New buys paused.");

      // New buys are resumed elsewhere (Advanced, Krell, another tab), and
      // the next market check reads the run again.
      fakes.getStatus.mockImplementation(async () => status({ entries_paused: false }));
      lastCheck = 200;
      await settle(30_000);

      expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain("On");
      expect(screen.queryByTestId("run-guided-pause-outcome")).toBeNull();
      expect(within(watch).getByRole("button", { name: "Pause new buys" }).hasAttribute("disabled")).toBe(false);
      expect(fakes.pauseEntries).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("tells the shell once the engine confirms it, as the Advanced panel does", async () => {
    const { client } = engine();
    const onStatusMutated = vi.fn();
    render(<GuidedRun {...props(client, { onStatusMutated })} />);
    const pause = await pauseButton();
    expect(onStatusMutated).not.toHaveBeenCalled();

    fireEvent.click(pause);

    await waitFor(() => {
      expect(screen.getByTestId("run-guided-pause-outcome").textContent).toBe("New buys paused.");
    });
    expect(onStatusMutated).toHaveBeenCalledTimes(1);
  });

  it("doesn't tell the shell after a refusal or an unknown outcome", async () => {
    const refused = engine();
    refused.fakes.pauseEntries.mockResolvedValue({
      schema_version: "1",
      code: "not_armed",
      ok: false,
      message: "no paper run is armed for kraken SUIUSD",
    } satisfies PaperCommandResult);
    const onRefused = vi.fn();
    render(<GuidedRun {...props(refused.client, { onStatusMutated: onRefused })} />);
    fireEvent.click(await pauseButton());
    await screen.findByTestId("run-guided-pause-outcome");
    expect(onRefused).not.toHaveBeenCalled();
    cleanup();

    const unknown = engine();
    unknown.fakes.pauseEntries.mockRejectedValue(new Error("connection reset"));
    const onUnknown = vi.fn();
    render(<GuidedRun {...props(unknown.client, { onStatusMutated: onUnknown })} />);
    fireEvent.click(await pauseButton());
    await screen.findByTestId("run-guided-pause-outcome");
    expect(onUnknown).not.toHaveBeenCalled();
  });
});

it("does not flash the fleet's On status before an immediately available paused read", async () => {
  const { client, fakes } = engine();
  fakes.getStatus.mockResolvedValue(status({ entries_paused: true }));
  const entries: string[] = [];
  render(<Profiler id="running" onRender={() => {
    const value = document.querySelector('[data-testid="run-guided-watch-entries"]')?.textContent;
    if (value) entries.push(value);
  }}><GuidedRun {...props(client)} /></Profiler>);
  await waitFor(() => expect(entries.some(text => text.includes("Paused"))).toBe(true));
  expect(entries.filter(text => text.includes("On"))).toEqual([]);
});

it("never flashes a stale Paused label before an immediate On reply", async () => {
  const { client, fakes } = engine([fleetRow({ entries_paused: true })]);
  fakes.getStatus.mockResolvedValue(status({ entries_paused: false }));
  const entries: string[] = [];
  render(<Profiler id="running" onRender={() => {
    const label = document.querySelector('[data-testid="run-guided-watch-entries"]')?.textContent;
    if (label) entries.push(label);
  }}><GuidedRun {...props(client)} /></Profiler>);
  await pauseButton();
  expect(entries.filter(text => text.includes("Paused"))).toEqual([]);
});
