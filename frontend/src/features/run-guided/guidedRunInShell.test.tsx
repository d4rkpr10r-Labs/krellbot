/**
 * Guided Run inside the shell (M39.13): an arm from Guided reaches the
 * shell's own after-arm handling, and a run's link opens that market in
 * Advanced without reloading the page.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  FleetArmedClient,
  FleetArmedDeployment,
  PaperArmDraftSummary,
  PaperClient,
  PaperStatus,
} from "../paper/client";
import type { PackLibraryClient } from "../packs/client";
import type { StrategyClient } from "../strategies/client";
import type { LibraryClient } from "../strategies/libraryClient";
import { WorkstationShell } from "../../shell/WorkstationShell";
import { clickShellNav } from "../../shell/navTestUtils";
import { readRunMode, writeRunMode } from "./runModePersistence";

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

function row(venue: string, pair: string, packId: string): FleetArmedDeployment {
  return {
    venue,
    pair,
    mode: "paper",
    pack_id: packId,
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

/** Krell's profile is unset (Guided), operations list nothing, and every other route is a 404. */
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

type Engine = { client: PaperClient & FleetArmedClient; armed: Array<{ venue: string; pair: string; pack: string }> };

function paperEngine(initial: Engine["armed"] = []): Engine {
  const armed = [...initial];
  const statusFor = (select?: { venue: string; pair: string }): PaperStatus => {
    const hit = armed.find((run) => run.venue === select?.venue && run.pair === select?.pair) ?? armed[0];
    return hit === undefined
      ? { schema_version: "1", armed: false }
      : { schema_version: "1", armed: true, venue: hit.venue, pair: hit.pair, mode: "paper", pack_id: hit.pack, entries_paused: false };
  };
  const client: PaperClient & FleetArmedClient = {
    getStatus: vi.fn(async (select?: { venue: string; pair: string }) => statusFor(select)),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
    arm: vi.fn(async () => {
      armed.push({ venue: "kraken", pair: "SUIUSD", pack: "starter-dual-ma-crossover" });
      return { schema_version: "1", code: "armed", ok: true, message: "armed" };
    }),
    listFleet: vi.fn(async () => ({
      schema_version: "1",
      armed: armed.length > 0,
      armed_count: armed.length,
      deployments: armed.map((run) => row(run.venue, run.pair, run.pack)),
    })),
  };
  return { client, armed };
}

function makeStrategyClient(): StrategyClient {
  return { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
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
  render(
    <WorkstationShell
      paperClient={paperClient}
      strategyClient={makeStrategyClient()}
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

describe("Guided Run in the shell", () => {
  it("shows the first-win toast after an arm from Guided", async () => {
    const { client } = paperEngine();
    renderShell(client);
    await openGuidedRun();
    const option = await screen.findByTestId("run-guided-strategy-rev-starter");
    fireEvent.click(within(option).getByRole("radio"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    fireEvent.click(screen.getByTestId("run-guided-next"));
    await waitFor(() => {
      expect((screen.getByTestId("run-guided-arm") as HTMLButtonElement).disabled).toBe(false);
    });
    expect(screen.queryByTestId("first-win-celebrate")).toBeNull();

    await act(async () => {
      fireEvent.click(screen.getByTestId("run-guided-arm"));
    });

    expect(client.arm).toHaveBeenCalledTimes(1);
    expect(await screen.findByTestId("first-win-celebrate")).toBeTruthy();
    expect(screen.getByTestId("run-guided").getAttribute("data-guided-step")).toBe("watch");
  });

  it("opens one of several runs on its own market in Advanced, without reloading the page", async () => {
    const { client } = paperEngine([
      { venue: "kraken", pair: "SUIUSD", pack: "starter-dual-ma-crossover" },
      { venue: "coinbase", pair: "BTC-USD", pack: "trend" },
    ]);
    renderShell(client);
    await openGuidedRun();
    const coinbase = await screen.findByTestId("run-guided-run-coinbase-BTC-USD");
    const link = within(coinbase).getByRole("link", { name: "Watch in Advanced" });

    // A dispatch that returns false had its default (the page load) prevented.
    expect(fireEvent.click(link)).toBe(false);

    expect(await screen.findByTestId("paper-status-panel")).toBeTruthy();
    await waitFor(() => {
      expect(client.getStatus).toHaveBeenCalledWith({ venue: "coinbase", pair: "BTC-USD" });
    });
    expect(window.location.search).toBe("?view=workstation&venue=coinbase&pair=BTC-USD");
    expect(readRunMode()).toBe("guided");
  });
});
