/**
 * A pause Guided's watch step confirms reaches the rest of the workstation
 * at once, as one the Advanced panel confirms does: the shell's
 * status-mutated signal re-reads operations, so the status strip doesn't
 * wait for its next five-second read to show the change.
 *
 * The engine is in-memory fakes and a stubbed fetch; no engine state is
 * touched.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { FleetArmedClient, PaperArmDraftSummary, PaperClient, PaperCommandResult, PaperStatus } from "../paper/client";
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

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** When each operations read was sent. */
let operationsReads: number[] = [];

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
        operationsReads.push(Date.now());
        return json({ schema_version: "1", live: {}, deployments: [], alerts: [] });
      }
      return json({ ok: false, code: "not_stubbed" }, 404);
    }),
  );
}

/** One paper run on kraken SUIUSD, new buys on until a confirmed pause. */
function paperEngine(): PaperClient & FleetArmedClient {
  const paused = { value: false };
  const status = (): PaperStatus => ({
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    pack_id: "starter-dual-ma-crossover",
    entries_paused: paused.value,
  });
  return {
    getStatus: vi.fn(async () => status()),
    pauseEntries: vi.fn(async (): Promise<PaperCommandResult> => {
      paused.value = true;
      return { schema_version: "1", code: "entries_paused", ok: true, message: "entries paused: kraken SUIUSD" };
    }),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    listOwnedDrafts: vi.fn().mockResolvedValue([DRAFT]),
    listFleet: vi.fn(async () => ({
      schema_version: "1",
      armed: true,
      armed_count: 1,
      deployments: [
        {
          venue: "kraken",
          pair: "SUIUSD",
          mode: "paper",
          pack_id: "starter-dual-ma-crossover",
          entries_paused: paused.value,
          last_tick_ts_ms: null,
          last_tick_result: "no tick yet",
          last_refusal_code: null,
          detail_href: "/?view=workstation&venue=kraken&pair=SUIUSD",
        },
      ],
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

beforeEach(() => {
  operationsReads = [];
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

describe("a pause Guided confirms", () => {
  it("re-reads operations at once, so the status strip doesn't lag", async () => {
    const strategyClient: StrategyClient = { create: vi.fn(), edit: vi.fn(), validate: vi.fn(), arm: vi.fn() };
    render(
      <WorkstationShell
        paperClient={paperEngine()}
        strategyClient={strategyClient}
        packClient={packClient}
        libraryClient={libraryClient}
      />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("kbot-shell").getAttribute("data-bootstrap-done")).toBe("1");
    });
    clickShellNav("Run");
    const watch = await screen.findByTestId("run-guided-running");
    await waitFor(() => {
      expect(screen.getByTestId("run-guided-watch-entries").textContent).toContain("On");
    });
    // The strip's own first read has gone out before the pause.
    await waitFor(() => {
      expect(operationsReads.length).toBeGreaterThan(0);
    });

    const pressedAt = Date.now();
    fireEvent.click(within(watch).getByRole("button", { name: "Pause new buys" }));
    await waitFor(() => {
      expect(screen.getByTestId("run-guided-pause-outcome").textContent).toBe("New buys paused.");
    });

    // Well inside the strip's five-second cadence: this read is the pause's.
    await waitFor(
      () => {
        expect(operationsReads.filter((at) => at >= pressedAt && at - pressedAt < 500)).not.toHaveLength(0);
      },
      { timeout: 500 },
    );
  });
});
