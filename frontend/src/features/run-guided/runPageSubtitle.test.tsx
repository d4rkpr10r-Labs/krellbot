/**
 * The Run page's subtitle follows what Guided shows (M41 "Run's controls
 * where a person looks"). It says "Set up a paper run one step at a time"
 * only while Guided offers the setup steps with no run going; while a run
 * goes it speaks of watching it, and while Guided is still checking for
 * runs it says neither.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  FleetArmedClient,
  FleetArmedDeployment,
  FleetArmedView,
  PaperArmDraftSummary,
  PaperClient,
  PaperStatus,
} from "../paper/client";
import type { PackLibraryClient } from "../packs/client";
import type { StrategyClient } from "../strategies/client";
import type { LibraryClient } from "../strategies/libraryClient";
import { WorkstationShell } from "../../shell/WorkstationShell";
import { clickShellNav } from "../../shell/navTestUtils";
import { writeRunMode } from "./runModePersistence";

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}

beforeAll(() => {
  if (typeof globalThis.ResizeObserver !== "function") {
    globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
  }
});

vi.mock("../../session", () => ({
  redeemBootstrap: (): Promise<void> => Promise.resolve(),
  recoverCsrf: (): Promise<boolean> => Promise.resolve(true),
  getCsrf: (): string => "csrf-test",
  issueReconnectToken: (): Promise<never> => Promise.reject(new Error("not stubbed")),
  redeemReconnectToken: (): Promise<void> => Promise.resolve(),
}));

const SETUP = "Set up a paper run one step at a time. It trades pretend money on this computer.";
const ANOTHER = "Set up another paper run one step at a time. It trades pretend money on this computer.";
const WATCH_ONE = "Watch your paper run. It trades pretend money on this computer.";
const WATCH_MANY = "Watch your paper runs. They trade pretend money on this computer.";
const NEUTRAL = "Start, watch and stop paper runs with pretend money.";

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

function row(venue: string, pair: string): FleetArmedDeployment {
  return {
    venue,
    pair,
    mode: "paper",
    pack_id: "starter-dual-ma-crossover",
    entries_paused: false,
    last_tick_ts_ms: null,
    last_tick_result: "no tick yet",
    last_refusal_code: null,
    detail_href: `/?view=workstation&venue=${venue}&pair=${pair}`,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** Krell's profile is unset, operations list nothing, and every other route is a 404. */
function stubEngine(): void {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://127.0.0.1");
      if (url.pathname === "/api/v1/krell/conversation") {
        return json({ ok: true, effect: "unchanged", messages: [], profile: { mode: null, answers: {} } });
      }
      if (url.pathname === "/api/v1/operations") {
        return json({ schema_version: "1", live: {}, deployments: [], alerts: [] });
      }
      return json({ ok: false, code: "not_stubbed" }, 404);
    }),
  );
}

type Market = { venue: string; pair: string };

function paperEngine(
  initial: Market[] = [],
  listFleet?: () => Promise<FleetArmedView>,
): PaperClient & FleetArmedClient {
  const armed = [...initial];
  const statusFor = (select?: Market): PaperStatus => {
    const hit = armed.find((run) => run.venue === select?.venue && run.pair === select?.pair) ?? armed[0];
    return hit === undefined
      ? { schema_version: "1", armed: false }
      : {
          schema_version: "1",
          armed: true,
          venue: hit.venue,
          pair: hit.pair,
          mode: "paper",
          pack_id: "starter-dual-ma-crossover",
          entries_paused: false,
        };
  };
  return {
    getStatus: vi.fn(async (select?: Market) => statusFor(select)),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
    arm: vi.fn(async () => {
      armed.push({ venue: "kraken", pair: "SUIUSD" });
      return { schema_version: "1", code: "armed", ok: true, message: "armed" };
    }),
    listFleet:
      listFleet ??
      vi.fn(async () => ({
        schema_version: "1",
        armed: armed.length > 0,
        armed_count: armed.length,
        deployments: armed.map((run) => row(run.venue, run.pair)),
      })),
  };
}

const packClient: PackLibraryClient = {
  listInstalled: vi.fn().mockResolvedValue([]),
  redeemActivation: vi.fn(),
};

const libraryClient: LibraryClient = {
  listOwned: vi.fn().mockResolvedValue([]),
  getJson: vi.fn().mockResolvedValue({
    revision_id: "rev-starter",
    state: "validated",
    bytes: JSON.stringify({ id: "starter-dual-ma-crossover", risk: { max_account_pct: 25 } }),
  }),
};

function renderShell(paperClient: PaperClient): void {
  const strategyClient: StrategyClient = { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
  render(
    <WorkstationShell
      paperClient={paperClient}
      strategyClient={strategyClient}
      packClient={packClient}
      libraryClient={libraryClient}
    />,
  );
}

async function openGuidedRun(): Promise<void> {
  await waitFor(() => {
    expect(screen.getByTestId("kbot-shell").getAttribute("data-bootstrap-done")).toBe("1");
  });
  clickShellNav("Run");
  await screen.findByTestId("run-guided");
}

function subtitle(): string {
  return screen.getByTestId("run-page-subtitle").textContent ?? "";
}

beforeEach(() => {
  window.localStorage.clear();
  window.history.replaceState(null, "", "/");
  writeRunMode("guided");
  stubEngine();
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  window.history.replaceState(null, "", "/");
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the Run page's subtitle in Guided", () => {
  it("offers to set up a paper run one step at a time while no run is going", async () => {
    renderShell(paperEngine());
    await openGuidedRun();
    await screen.findByTestId("run-guided-strategy-list");
    expect(subtitle()).toBe(SETUP);
  });

  it("speaks of watching the run while one is going, never of setting one up", async () => {
    renderShell(paperEngine([{ venue: "kraken", pair: "SUIUSD" }]));
    await openGuidedRun();
    await screen.findByTestId("run-guided-running");
    expect(subtitle()).toBe(WATCH_ONE);
    expect(subtitle()).not.toContain("Set up a paper run");
  });

  it("speaks of runs when several are going", async () => {
    renderShell(
      paperEngine([
        { venue: "kraken", pair: "SUIUSD" },
        { venue: "coinbase", pair: "BTC-USD" },
      ]),
    );
    await openGuidedRun();
    await screen.findByTestId("run-guided-runs");
    expect(subtitle()).toBe(WATCH_MANY);
  });

  it("says another run is being set up after Start another paper run, and goes back with the runs", async () => {
    renderShell(paperEngine([{ venue: "kraken", pair: "SUIUSD" }]));
    await openGuidedRun();
    await screen.findByTestId("run-guided-running");

    fireEvent.click(screen.getByTestId("run-guided-start-another"));
    await screen.findByTestId("run-guided-strategy-list");
    expect(subtitle()).toBe(ANOTHER);
    expect(subtitle()).not.toContain("Set up a paper run");

    fireEvent.click(screen.getByTestId("run-guided-back"));
    await screen.findByTestId("run-guided-running");
    expect(subtitle()).toBe(WATCH_ONE);
  });

  it("says neither while Guided is still checking for runs going", async () => {
    let answer: (view: FleetArmedView) => void = () => undefined;
    const pending = new Promise<FleetArmedView>((resolve) => {
      answer = resolve;
    });
    renderShell(paperEngine([], () => pending));
    await openGuidedRun();
    expect(screen.getByTestId("run-guided-loading")).toBeTruthy();
    expect(subtitle()).toBe(NEUTRAL);

    await act(async () => {
      answer({ schema_version: "1", armed: true, armed_count: 1, deployments: [row("kraken", "SUIUSD")] });
    });
    await screen.findByTestId("run-guided-running");
    expect(subtitle()).toBe(WATCH_ONE);
  });

  it("follows Guided from setup to watching after an arm", async () => {
    renderShell(paperEngine());
    await openGuidedRun();
    const option = await screen.findByTestId("run-guided-strategy-rev-starter");
    expect(subtitle()).toBe(SETUP);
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
    await screen.findByTestId("run-guided-running");
    expect(subtitle()).toBe(WATCH_ONE);
  });
});
