/**
 * Guided arm and watch (M39.13): review arms through the same `paper.arm`
 * request the Advanced form sends, then a watch step shows the run in plain
 * words from the engine's own reads, with a link to Advanced. With paper runs
 * already going, Guided shows them instead of the setup steps.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  FleetArmedDeployment,
  FleetArmedView,
  PaperArmDraftSummary,
  PaperChart,
  PaperCommandResult,
  PaperPosition,
  PaperStatus,
} from "../paper/client";
import { PaperCommandRefusalError } from "../paper/client";
import type { PaperHealth } from "../paper/paperHealth";
import type { PolicyRead } from "../settings/userPolicyClient";
import { GuidedRun, type GuidedPaperClient, type GuidedRunProps } from "./GuidedRun";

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

const SELECT = { venue: "kraken", pair: "SUIUSD" };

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

function position(over: Partial<PaperPosition> = {}): PaperPosition {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    free_cash: "1000",
    holdings: [],
    as_of_run: null,
    ...over,
  };
}

function chart(over: Partial<PaperChart> = {}): PaperChart {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    pack_id: "starter-dual-ma-crossover",
    starting_cash: "1000",
    pnl: [],
    position: [],
    marks: [],
    ...over,
  };
}

function health(over: Partial<PaperHealth> = {}): PaperHealth {
  return {
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    pack_id: "starter-dual-ma-crossover",
    state: "waiting",
    failure_code: null,
    last_check: null,
    last_success: null,
    scheduler_installed: true,
    scheduler_enabled: true,
    scheduler_error: false,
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

type Fakes = {
  [K in keyof Required<GuidedPaperClient>]: ReturnType<typeof vi.fn>;
};

/** A paper engine with nothing armed until `arm` is confirmed. */
function engine(): { client: GuidedPaperClient; fakes: Fakes; armed: { value: boolean } } {
  const armed = { value: false };
  const fakes: Fakes = {
    listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
    listFleet: vi.fn(async () => fleet(armed.value ? [fleetRow()] : [])),
    arm: vi.fn(async (): Promise<PaperCommandResult> => {
      armed.value = true;
      return { schema_version: "1", code: "armed", ok: true, message: "armed" };
    }),
    getStatus: vi.fn(async () => (armed.value ? status() : { schema_version: "1", armed: false })),
    getHealth: vi.fn(async () => health()),
    getPosition: vi.fn(async () => position()),
    getChart: vi.fn(async () => chart()),
  };
  return { client: fakes as unknown as GuidedPaperClient, fakes, armed };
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
    setDailyLossLimit: vi.fn().mockResolvedValue({ schema_version: "1", ok: true, code: "daily_loss_limit_set" }),
    onOpenStrategies: vi.fn(),
    onAskKrell: vi.fn(),
    onOpenAgentLimits: vi.fn(),
    onWatchInAdvanced: vi.fn(),
    onOpenRehearsal: vi.fn(),
    ...over,
  };
}

function step(): string | null {
  return screen.getByTestId("run-guided").getAttribute("data-guided-step");
}

async function walkToReview(lossLimit = ""): Promise<void> {
  const option = await screen.findByTestId("run-guided-strategy-rev-starter");
  fireEvent.click(within(option).getByRole("radio"));
  fireEvent.click(screen.getByTestId("run-guided-next"));
  fireEvent.click(screen.getByTestId("run-guided-next"));
  if (lossLimit !== "") {
    fireEvent.change(screen.getByTestId("run-guided-loss-limit"), { target: { value: lossLimit } });
  }
  fireEvent.click(screen.getByTestId("run-guided-next"));
  expect(step()).toBe("review");
  await waitFor(() => {
    expect((screen.getByTestId("run-guided-arm") as HTMLButtonElement).disabled).toBe(false);
  });
}

async function pressArm(): Promise<void> {
  await act(async () => {
    fireEvent.click(screen.getByTestId("run-guided-arm"));
  });
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("arming from the review step", () => {
  it("arms through the same paper.arm request the Advanced form sends, then shows the watch step with focus on its title", async () => {
    const { client, fakes } = engine();
    const onPaperArmed = vi.fn();
    render(<GuidedRun {...props(client, { onPaperArmed })} />);
    await walkToReview();
    expect(screen.getByTestId("run-guided-arm").textContent).toBe("Arm on paper");

    await pressArm();

    expect(fakes.arm).toHaveBeenCalledTimes(1);
    expect(fakes.arm).toHaveBeenCalledWith({
      revision_id: "rev-starter",
      venue: "kraken",
      mode: "paper",
      paper_balance: "1000",
    });
    await waitFor(() => {
      expect(step()).toBe("watch");
    });
    const title = screen.getByTestId("run-guided-title");
    expect(title.textContent).toBe("Your paper run");
    await waitFor(() => {
      expect(document.activeElement).toBe(screen.getByTestId("run-guided-title"));
    });
    expect(onPaperArmed).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("run-guided-progress")?.textContent ?? "").not.toMatch(/Step \d of/);
  });

  it("offers the armed balance again next time, as the Advanced form does", async () => {
    const { client } = engine();
    render(<GuidedRun {...props(client)} />);
    await walkToReview();
    fireEvent.click(screen.getByTestId("run-guided-back"));
    fireEvent.change(screen.getByTestId("run-guided-balance"), { target: { value: "2500" } });
    fireEvent.click(screen.getByTestId("run-guided-next"));
    await pressArm();
    await waitFor(() => {
      expect(step()).toBe("watch");
    });
    expect(window.localStorage.getItem("krellbot.paper.lastArmedBalance")).toBe("2500");
  });

  it("sets the chosen daily loss limit on the new run through risk.set_daily_loss_limit, and says so", async () => {
    const { client } = engine();
    const setDailyLossLimit = vi.fn().mockResolvedValue({ schema_version: "1", ok: true });
    render(<GuidedRun {...props(client, { setDailyLossLimit })} />);
    await walkToReview("10");
    await pressArm();
    await waitFor(() => {
      expect(step()).toBe("watch");
    });
    expect(setDailyLossLimit).toHaveBeenCalledWith("kraken", "SUIUSD", "10");
    expect(screen.getByTestId("run-guided-watch-loss-limit").textContent).toContain("10%");
  });

  it("says plainly when the run started but the daily loss limit was refused, with the engine's reason", async () => {
    const { client } = engine();
    const setDailyLossLimit = vi
      .fn()
      .mockResolvedValue({ schema_version: "1", ok: false, code: "invalid_pct", message: "pct must be at most 100" });
    render(<GuidedRun {...props(client, { setDailyLossLimit })} />);
    await walkToReview("10");
    await pressArm();
    await waitFor(() => {
      expect(step()).toBe("watch");
    });
    const note = screen.getByTestId("run-guided-watch-loss-limit");
    expect(note.textContent).toContain("pct must be at most 100");
    expect(note.textContent).toMatch(/Advanced/);
  });

  it("sends no daily loss limit when none was chosen", async () => {
    const { client } = engine();
    const setDailyLossLimit = vi.fn();
    render(<GuidedRun {...props(client, { setDailyLossLimit })} />);
    await walkToReview();
    await pressArm();
    await waitFor(() => {
      expect(step()).toBe("watch");
    });
    expect(setDailyLossLimit).not.toHaveBeenCalled();
    expect(screen.queryByTestId("run-guided-watch-loss-limit")).toBeNull();
  });

  it("shows the engine's refusal in plain words, stays on review, and lets the person go Back", async () => {
    const { client, fakes } = engine();
    fakes.arm.mockResolvedValue({
      schema_version: "1",
      ok: false,
      code: "over_reserved",
      message: "paper balances would exceed account cash",
    });
    const setDailyLossLimit = vi.fn();
    render(<GuidedRun {...props(client, { setDailyLossLimit })} />);
    await walkToReview("10");
    await pressArm();

    const refused = await screen.findByTestId("run-guided-arm-refused");
    expect(refused.getAttribute("role")).toBe("alert");
    expect(refused.textContent).toContain("The run didn't start");
    expect(refused.textContent).toContain("paper balances would exceed account cash");
    expect(step()).toBe("review");
    expect(setDailyLossLimit).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("run-guided-back"));
    expect(step()).toBe("limits");
  });

  it("never sends the arm again when its outcome is unknown, and checks the run before allowing another try", async () => {
    const { client, fakes } = engine();
    fakes.arm.mockRejectedValueOnce(new Error("network down"));
    render(<GuidedRun {...props(client)} />);
    await walkToReview();
    await pressArm();

    const unknown = await screen.findByTestId("run-guided-arm-unknown");
    expect(unknown.textContent).toContain("network down");
    const arm = screen.getByTestId("run-guided-arm") as HTMLButtonElement;
    expect(arm.disabled).toBe(true);
    fireEvent.click(arm);
    expect(fakes.arm).toHaveBeenCalledTimes(1);

    await act(async () => {
      fireEvent.click(within(unknown).getByRole("button", { name: "Check the run" }));
    });
    expect(fakes.getStatus).toHaveBeenCalledWith(SELECT);
    expect((await screen.findByTestId("run-guided-arm-not-started")).textContent).toMatch(/No run started/);
    expect((screen.getByTestId("run-guided-arm") as HTMLButtonElement).disabled).toBe(false);
    expect(fakes.arm).toHaveBeenCalledTimes(1);
  });

  it("goes to the watch step when a check finds the run did start after all", async () => {
    const { client, fakes, armed } = engine();
    fakes.arm.mockImplementationOnce(async () => {
      armed.value = true;
      throw new Error("connection reset");
    });
    render(<GuidedRun {...props(client)} />);
    await walkToReview();
    await pressArm();
    const unknown = await screen.findByTestId("run-guided-arm-unknown");
    await act(async () => {
      fireEvent.click(within(unknown).getByRole("button", { name: "Check the run" }));
    });
    await waitFor(() => {
      expect(step()).toBe("watch");
    });
    expect(fakes.arm).toHaveBeenCalledTimes(1);
  });

  it("sends one arm for a double press", async () => {
    const { client, fakes } = engine();
    let release: (value: PaperCommandResult) => void = () => undefined;
    fakes.arm.mockImplementationOnce(
      () =>
        new Promise<PaperCommandResult>((resolve) => {
          release = resolve;
        }),
    );
    render(<GuidedRun {...props(client)} />);
    await walkToReview();
    const arm = screen.getByTestId("run-guided-arm") as HTMLButtonElement;
    fireEvent.click(arm);
    fireEvent.click(arm);
    expect(arm.textContent).toBe("Arming…");
    expect(arm.disabled).toBe(true);
    expect((screen.getByTestId("run-guided-back") as HTMLButtonElement).disabled).toBe(true);
    await act(async () => {
      release({ schema_version: "1", code: "armed", ok: true });
    });
    expect(fakes.arm).toHaveBeenCalledTimes(1);
  });

  it("keeps Arm off while paper runs are turned off in Settings → Agents & limits", async () => {
    const { client, fakes } = engine();
    const off: PolicyRead = ALLOWED.ok ? { ...ALLOWED, policy: { ...ALLOWED.policy, allow_paper_arm: false } } : ALLOWED;
    render(<GuidedRun {...props(client, { loadPolicy: vi.fn().mockResolvedValue(off) })} />);
    const option = await screen.findByTestId("run-guided-strategy-rev-starter");
    fireEvent.click(within(option).getByRole("radio"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    await screen.findByTestId("run-guided-paper-off");
    fireEvent.click(screen.getByTestId("run-guided-next"));
    expect((screen.getByTestId("run-guided-arm") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByTestId("run-guided-arm"));
    expect(fakes.arm).not.toHaveBeenCalled();
  });
});

describe("the watch step", () => {
  it("shows the run in plain words from the engine's reads, with the engine's paper label", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValue(fleet([fleetRow()]));
    fakes.getStatus.mockResolvedValue(status({ entries_paused: true }));
    fakes.getHealth.mockResolvedValue(health({ state: "filled", last_check: 1795935447 }));
    fakes.getPosition.mockResolvedValue(
      position({ holdings: [{ symbol: "SUI", qty: "8.29598" }], free_cash: "750.000160300" }),
    );
    fakes.getChart.mockResolvedValue(chart({ pnl: [{ ts_ms: 1795935447448, value: "-0.9960153588" }] }));
    const loadTimeframe = vi.fn().mockResolvedValue("1h");
    render(<GuidedRun {...props(client, { loadTimeframe })} />);

    const watch = await screen.findByTestId("run-guided-running");
    expect(step()).toBe("watch");
    expect(screen.queryByTestId("run-guided-strategy-list")).toBeNull();
    await waitFor(() => {
      expect(within(watch).getByTestId("run-guided-watch-pnl").textContent).toContain("-1.00 USD");
    });
    expect(within(watch).getByTestId("run-guided-watch-strategy").textContent).toContain("starter-dual-ma-crossover");
    expect(within(watch).getByTestId("run-guided-watch-market").textContent).toContain("kraken SUIUSD");
    expect(within(watch).getByTestId("run-guided-watch-timeframe").textContent).toContain("one price bar every hour");
    expect(within(watch).getByTestId("run-guided-watch-entries").textContent).toContain("Paused");
    const check = within(watch).getByTestId("run-guided-watch-last-check").textContent ?? "";
    expect(check).toContain(new Date(1795935447 * 1000).toLocaleString());
    expect(check).toContain("A simulated trade was made.");
    expect(within(watch).getByTestId("run-guided-watch-position").textContent).toContain(
      "Holding 8.29598 SUI, with 750.00 USD of pretend cash left",
    );
    for (const id of ["position", "pnl"]) {
      expect(within(watch).getByTestId(`run-guided-watch-${id}`).textContent).toContain("Paper · simulated");
    }
    expect(watch.textContent).toMatch(/not evidence of live returns/);
    expect(fakes.getStatus).toHaveBeenCalledWith(SELECT);
    expect(fakes.getPosition).toHaveBeenCalledWith(SELECT);
    expect(fakes.getHealth).toHaveBeenCalledWith(SELECT);
    expect(loadTimeframe).toHaveBeenCalledWith(SELECT);
    expect(fakes.arm).not.toHaveBeenCalled();
  });

  it("draws the Paper · simulated tag only when the engine's read says paper", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValue(fleet([fleetRow()]));
    fakes.getStatus.mockResolvedValue(status());
    fakes.getPosition.mockResolvedValue(position({ mode: undefined }));
    fakes.getChart.mockResolvedValue(chart({ mode: undefined }));
    render(<GuidedRun {...props(client)} />);
    const positionRow = await screen.findByTestId("run-guided-watch-position");
    await waitFor(() => {
      expect(positionRow.textContent).toContain("No open position");
    });
    expect(positionRow.textContent).not.toContain("Paper · simulated");
    expect(screen.getByTestId("run-guided-watch-pnl").textContent).not.toContain("Paper · simulated");
  });

  it("says there is no P&L before the first simulated trade, and that the first market check is still to come", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValue(fleet([fleetRow()]));
    fakes.getStatus.mockResolvedValue(status());
    render(<GuidedRun {...props(client)} />);
    const pnl = await screen.findByTestId("run-guided-watch-pnl");
    await waitFor(() => {
      expect(pnl.textContent).toContain("No simulated trades yet");
    });
    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-last-check").textContent).toContain(
        "Waiting for the first market check.",
      );
    });
  });

  it("updates after a new market check, on the same 30-second health read the Advanced panel makes", async () => {
    vi.useFakeTimers();
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValue(fleet([fleetRow()]));
    fakes.getStatus.mockResolvedValue(status());
    render(<GuidedRun {...props(client)} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByTestId("run-guided-watch-position").textContent).toContain("No open position");
    const positionReads = fakes.getPosition.mock.calls.length;

    fakes.getHealth.mockResolvedValue(health({ state: "filled", last_check: 1795935447 }));
    fakes.getPosition.mockResolvedValue(position({ holdings: [{ symbol: "SUI", qty: "8.29598" }], free_cash: "750" }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(29_000);
    });
    expect(fakes.getPosition.mock.calls.length).toBe(positionReads);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(fakes.getPosition.mock.calls.length).toBe(positionReads + 1);
    expect(screen.getByTestId("run-guided-watch-position").textContent).toContain("Holding 8.29598 SUI");

    // The next health read with no new market check reads nothing else.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(fakes.getPosition.mock.calls.length).toBe(positionReads + 1);
  });

  it("links to Advanced, and names Advanced as the place to pause or stop", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValue(fleet([fleetRow()]));
    fakes.getStatus.mockResolvedValue(status());
    const onWatchInAdvanced = vi.fn();
    render(<GuidedRun {...props(client, { onWatchInAdvanced })} />);
    const watch = await screen.findByTestId("run-guided-running");
    expect(watch.textContent).toMatch(/pause new buys or stop the run/i);
    fireEvent.click(within(watch).getByRole("link", { name: "See every detail in Advanced" }));
    expect(onWatchInAdvanced).toHaveBeenCalledTimes(1);
  });

  it("goes back to the setup steps when the watched run is no longer going", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValueOnce(fleet([fleetRow()])).mockResolvedValue(fleet([]));
    fakes.getStatus.mockResolvedValue({ schema_version: "1", armed: false });
    render(<GuidedRun {...props(client)} />);
    await waitFor(() => {
      expect(step()).toBe("strategy");
    });
    expect(screen.getByTestId("run-guided-progress").textContent).toBe("Step 1 of 4");
  });
});

describe("paper runs already going when Run opens", () => {
  it("shows the run that is going instead of the setup steps", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValue(fleet([fleetRow()]));
    fakes.getStatus.mockResolvedValue(status());
    render(<GuidedRun {...props(client)} />);
    expect(screen.queryByTestId("run-guided-strategy-list")).toBeNull();
    await screen.findByTestId("run-guided-running");
    expect(step()).toBe("watch");
    expect(screen.queryByTestId("run-guided-next")).toBeNull();
    expect(document.activeElement).not.toBe(screen.getByTestId("run-guided-title"));
  });

  it("lists several runs in short form and links each one to that run in Advanced", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValue(
      fleet([
        fleetRow({ last_tick_ts_ms: 1795935447000 }),
        fleetRow({
          venue: "coinbase",
          pair: "BTC-USD",
          pack_id: "trend",
          entries_paused: true,
          detail_href: "/?view=workstation&venue=coinbase&pair=BTC-USD",
        }),
      ]),
    );
    const onOpenRunInAdvanced = vi.fn();
    render(<GuidedRun {...props(client, { onOpenRunInAdvanced })} />);
    const list = await screen.findByTestId("run-guided-runs");
    expect(screen.getByTestId("run-guided-title").textContent).toBe("Your paper runs");
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0].textContent).toContain("starter-dual-ma-crossover");
    expect(items[0].textContent).toContain("kraken SUIUSD");
    expect(items[0].textContent).toContain("New buys on");
    expect(items[0].textContent).toContain(new Date(1795935447000).toLocaleString());
    expect(items[1].textContent).toContain("New buys paused");
    expect(items[1].textContent).toContain("No market check yet");
    const link = within(items[1]).getByRole("link", { name: "Watch in Advanced" });
    expect(link.getAttribute("href")).toBe("/?view=workstation&venue=coinbase&pair=BTC-USD");
    fireEvent.click(link);
    expect(onOpenRunInAdvanced).toHaveBeenCalledWith(
      "/?view=workstation&venue=coinbase&pair=BTC-USD",
      "coinbase",
      "BTC-USD",
    );
    expect(fakes.getStatus).not.toHaveBeenCalled();
  });

  it("keeps showing the runs still going after one of several stops, never the setup steps", async () => {
    const { client, fakes } = engine();
    const other = fleetRow({
      venue: "coinbase",
      pair: "BTC-USD",
      pack_id: "trend",
      detail_href: "/?view=workstation&venue=coinbase&pair=BTC-USD",
    });
    fakes.listFleet.mockResolvedValueOnce(fleet([fleetRow(), other])).mockResolvedValue(fleet([other]));
    fakes.getStatus.mockResolvedValue(status({ venue: "coinbase", pair: "BTC-USD", pack_id: "trend" }));
    const view = render(<GuidedRun {...props(client, { armedRunCount: 2 })} />);
    await screen.findByTestId("run-guided-runs");

    // The shell's operations read sees one run stop.
    view.rerender(<GuidedRun {...props(client, { armedRunCount: 1 })} />);
    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-market").textContent).toContain("coinbase BTC-USD");
    });
    expect(step()).toBe("watch");
    expect(screen.queryByTestId("run-guided-strategy-list")).toBeNull();
    expect(fakes.listFleet).toHaveBeenCalledTimes(2);
  });

  it("shows the setup steps once no run is going", async () => {
    const { client } = engine();
    render(<GuidedRun {...props(client)} />);
    expect(await screen.findByTestId("run-guided-strategy-list")).toBeTruthy();
    expect(screen.queryByTestId("run-guided-running")).toBeNull();
  });

  it("says so when the runs can't be checked, and still offers the setup", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockRejectedValue(new Error("paper fleet list failed: 503"));
    render(<GuidedRun {...props(client)} />);
    const hint = await screen.findByTestId("run-guided-runs-failed");
    expect(hint.textContent).toContain("paper fleet list failed: 503");
    expect(await screen.findByTestId("run-guided-strategy-list")).toBeTruthy();
  });

  it("follows the shell's count when it has no list to read, and links to Advanced", () => {
    const onWatchInAdvanced = vi.fn();
    const client: GuidedPaperClient = { listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]) };
    render(<GuidedRun {...props(client, { armedRunCount: 1, onWatchInAdvanced })} />);
    expect(step()).toBe("watch");
    const watch = screen.getByTestId("run-guided-running");
    fireEvent.click(within(watch).getByRole("link", { name: "See every detail in Advanced" }));
    expect(onWatchInAdvanced).toHaveBeenCalledTimes(1);
  });
});

describe("an arm whose outcome is unknown", () => {
  const TWO_MARKETS: PaperArmDraftSummary = {
    ...DRAFT,
    markets: [
      { venue: "kraken", pair: "SUIUSD" },
      { venue: "coinbase", pair: "BTC-USD" },
    ],
  };

  /** The engine armed kraken SUIUSD, but the arm request threw. */
  function armedButLost(): { client: GuidedPaperClient; fakes: Fakes } {
    const { client, fakes, armed } = engine();
    fakes.listOwnedDrafts.mockResolvedValue([TWO_MARKETS]);
    fakes.arm.mockImplementationOnce(async () => {
      armed.value = true;
      throw new Error("connection reset");
    });
    fakes.getStatus.mockImplementation(async (select?: { venue: string; pair: string }) =>
      armed.value && select?.venue === "kraken" && select.pair === "SUIUSD"
        ? status()
        : { schema_version: "1", armed: false },
    );
    return { client, fakes };
  }

  function chooseCoinbaseAndReturnToReview(): void {
    fireEvent.click(screen.getByTestId("run-guided-back"));
    fireEvent.click(screen.getByTestId("run-guided-back"));
    expect(step()).toBe("market");
    fireEvent.click(within(screen.getByTestId("run-guided-market-coinbase-BTC-USD")).getByRole("radio"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    expect(step()).toBe("review");
  }

  it("checks the market the unknown arm was sent for after the choices change", async () => {
    const { client, fakes } = armedButLost();
    render(<GuidedRun {...props(client)} />);
    await walkToReview();
    await pressArm();
    await screen.findByTestId("run-guided-arm-unknown");

    chooseCoinbaseAndReturnToReview();
    const unknown = screen.getByTestId("run-guided-arm-unknown");
    expect(unknown.textContent).toContain("Kraken · SUI/USD");
    await act(async () => {
      fireEvent.click(within(unknown).getByRole("button", { name: "Check the run" }));
    });

    expect(fakes.getStatus).toHaveBeenCalledWith({ venue: "kraken", pair: "SUIUSD" });
    expect(fakes.getStatus).not.toHaveBeenCalledWith({ venue: "coinbase", pair: "BTC-USD" });
    await waitFor(() => {
      expect(step()).toBe("watch");
    });
    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-market").textContent).toContain("kraken SUIUSD");
    });
    expect(screen.getByTestId("run-guided-watch-strategy").textContent).toContain("Dual moving average");
    expect(fakes.arm).toHaveBeenCalledTimes(1);
  });

  it("keeps Arm off until a check settles it, even after the choices change", async () => {
    const { client, fakes } = armedButLost();
    render(<GuidedRun {...props(client)} />);
    await walkToReview();
    await pressArm();
    await screen.findByTestId("run-guided-arm-unknown");
    chooseCoinbaseAndReturnToReview();

    const arm = screen.getByTestId("run-guided-arm") as HTMLButtonElement;
    expect(arm.disabled).toBe(true);
    fireEvent.click(arm);
    expect(fakes.arm).toHaveBeenCalledTimes(1);
  });

  it("puts focus back on Arm when a check finds no run started", async () => {
    const { client, fakes } = engine();
    fakes.arm.mockRejectedValueOnce(new Error("network down"));
    render(<GuidedRun {...props(client)} />);
    await walkToReview();
    await pressArm();
    const unknown = await screen.findByTestId("run-guided-arm-unknown");
    await act(async () => {
      fireEvent.click(within(unknown).getByRole("button", { name: "Check the run" }));
    });
    expect((await screen.findByTestId("run-guided-arm-not-started")).textContent).toContain("Kraken · SUI/USD");
    await waitFor(() => {
      expect(document.activeElement).toBe(screen.getByTestId("run-guided-arm"));
    });
  });

  it("shows a refusal the engine sent with an HTTP error as a refusal, not as an unknown outcome", async () => {
    const { client, fakes } = engine();
    fakes.arm.mockRejectedValueOnce(new PaperCommandRefusalError("draft_not_found", "draft rev-starter not found"));
    render(<GuidedRun {...props(client)} />);
    await walkToReview();
    await pressArm();
    const refused = await screen.findByTestId("run-guided-arm-refused");
    expect(refused.textContent).toContain("draft rev-starter not found");
    expect(screen.queryByTestId("run-guided-arm-unknown")).toBeNull();
    expect((screen.getByTestId("run-guided-arm") as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("runs reads after an arm", () => {
  it("keeps showing the run it just armed when the next runs read fails, and says the read failed", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValueOnce(fleet([])).mockRejectedValue(new Error("paper fleet list failed: 503"));
    render(<GuidedRun {...props(client)} />);
    await walkToReview();
    await pressArm();

    expect((await screen.findByTestId("run-guided-runs-failed")).textContent).toContain(
      "paper fleet list failed: 503",
    );
    expect(step()).toBe("watch");
    expect(screen.getByTestId("run-guided-title").textContent).toBe("Your paper run");
    expect(screen.getByTestId("run-guided-progress").textContent).not.toMatch(/Step \d of 4/);
  });

  it("drops the run it armed once a later read no longer lists it, and a slow read after that doesn't bring it back", async () => {
    const { client, fakes } = engine();
    fakes.listFleet
      .mockResolvedValueOnce(fleet([]))
      .mockResolvedValueOnce(fleet([fleetRow()]))
      .mockResolvedValueOnce(fleet([]))
      .mockImplementation(() => new Promise<FleetArmedView>(() => undefined));
    const view = render(<GuidedRun {...props(client)} />);
    await walkToReview();
    await pressArm();
    await waitFor(() => {
      expect(fakes.listFleet).toHaveBeenCalledTimes(2);
    });
    expect(step()).toBe("watch");

    // The run stops; the shell's count changes and the runs are read again.
    view.rerender(<GuidedRun {...props(client, { armedRunCount: 1 })} />);
    await waitFor(() => {
      expect(step()).toBe("strategy");
    });
    // The next read is slow: Guided stays on the setup steps meanwhile.
    view.rerender(<GuidedRun {...props(client, { armedRunCount: 2 })} />);
    expect(fakes.listFleet).toHaveBeenCalledTimes(4);
    expect(step()).toBe("strategy");
    expect(screen.queryByTestId("run-guided-running")).toBeNull();
  });

  it("announces the setup title when the run stops while focus is on the watch title", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValueOnce(fleet([fleetRow()])).mockResolvedValue(fleet([]));
    fakes.getStatus.mockResolvedValue(status());
    const view = render(<GuidedRun {...props(client, { armedRunCount: 1 })} />);
    await screen.findByTestId("run-guided-running");
    const watchTitle = screen.getByTestId("run-guided-title");
    expect(watchTitle.textContent).toBe("Your paper run");
    act(() => {
      watchTitle.focus();
    });
    expect(document.activeElement).toBe(watchTitle);
    const focused: string[] = [];
    const onFocusIn = (event: FocusEvent): void => {
      focused.push((event.target as HTMLElement).textContent ?? "");
    };
    document.addEventListener("focusin", onFocusIn);
    try {
      // The shell's operations read sees the run stop.
      view.rerender(<GuidedRun {...props(client, { armedRunCount: 0 })} />);
      await waitFor(() => {
        expect(step()).toBe("strategy");
      });
      // The focus event is what a screen reader announces: wait for it, never assume its timing.
      await waitFor(() => {
        expect(focused).toContain("Pick a strategy");
      });
      expect(document.activeElement).toBe(screen.getByTestId("run-guided-title"));
      expect(screen.getByTestId("run-guided-title")).not.toBe(watchTitle);
    } finally {
      document.removeEventListener("focusin", onFocusIn);
    }
  });

  it("moves focus to the setup title when the watched run stops", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValueOnce(fleet([fleetRow()])).mockResolvedValue(fleet([]));
    fakes.getStatus.mockResolvedValue({ schema_version: "1", armed: false });
    render(<GuidedRun {...props(client)} />);
    await screen.findByTestId("run-guided-running");
    await waitFor(() => {
      expect(step()).toBe("strategy");
    });
    await waitFor(() => {
      expect(document.activeElement).toBe(screen.getByTestId("run-guided-title"));
    });
  });
});

describe("slow reads", () => {
  it("says it is reading the limits on review, with Arm off until they are read", async () => {
    const { client } = engine();
    render(<GuidedRun {...props(client, { loadPolicy: () => new Promise<PolicyRead>(() => undefined) })} />);
    const option = await screen.findByTestId("run-guided-strategy-rev-starter");
    fireEvent.click(within(option).getByRole("radio"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    expect(step()).toBe("review");
    expect(screen.getByTestId("run-guided-policy-reading").textContent).toBe("Reading your limits…");
    expect((screen.getByTestId("run-guided-arm") as HTMLButtonElement).disabled).toBe(true);
  });

  it("says so when the runs read has no answer after 10 seconds, and offers Try again", async () => {
    vi.useFakeTimers();
    const { client, fakes } = engine();
    fakes.listFleet.mockImplementation(() => new Promise<FleetArmedView>(() => undefined));
    render(<GuidedRun {...props(client)} />);
    expect(screen.getByTestId("run-guided-loading")).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(9_000);
    });
    expect(screen.queryByTestId("run-guided-runs-slow")).toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    const slow = screen.getByTestId("run-guided-runs-slow");
    expect(slow.textContent).toMatch(/taking longer than usual/);
    fireEvent.click(within(slow).getByRole("button", { name: "Try again" }));
    expect(fakes.listFleet).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId("run-guided-runs-slow")).toBeNull();
  });
});

describe("watching one run in Advanced", () => {
  it("opens Advanced on the watched market when the shell can, with the same link", async () => {
    const { client, fakes } = engine();
    fakes.listFleet.mockResolvedValue(fleet([fleetRow()]));
    fakes.getStatus.mockResolvedValue(status());
    const onOpenRunInAdvanced = vi.fn();
    const onWatchInAdvanced = vi.fn();
    render(<GuidedRun {...props(client, { onOpenRunInAdvanced, onWatchInAdvanced })} />);
    const watch = await screen.findByTestId("run-guided-running");
    fireEvent.click(within(watch).getByRole("link", { name: "See every detail in Advanced" }));
    expect(onOpenRunInAdvanced).toHaveBeenCalledWith("/?view=workstation&venue=kraken&pair=SUIUSD", "kraken", "SUIUSD");
    expect(onWatchInAdvanced).not.toHaveBeenCalled();
  });
});
