/**
 * A stop from the Armed fleet or the Armed paper run records comes into view
 * across Run (M39.40, finding B7): the row command, once confirmed, sends
 * Run's refresh signal (M39.33), so Paper status's "Showing 1 of N armed
 * deployments" counts what is left and the other list drops the stopped run.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { WorkstationShell } from "../../shell/WorkstationShell";
import { clickShellNav } from "../../shell/navTestUtils";
import { chooseAdvancedRunMode } from "../run-guided/runModeTestUtils";
import type {
  FleetArmedClient,
  FleetFreshnessClient,
  ForwardPaperLedgerClient,
  PaperArmedClient,
  PaperClient,
  PaperStatusSelect,
} from "./client";

vi.mock("../../session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../session")>()),
  redeemBootstrap: vi.fn(async () => undefined),
  recoverCsrf: vi.fn(async () => true),
}));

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

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

type Run = { venue: string; pair: string; pack_id: string };

const SOL: Run = { venue: "kraken", pair: "SOLUSD", pack_id: "mode-dca" };
const ETH: Run = { venue: "coinbase", pair: "ETH-USD", pack_id: "x-eth-breakout" };
const BTC: Run = { venue: "binance", pair: "BTCUSDT", pack_id: "btc-sma-cross" };

const same = (run: Run, select: PaperStatusSelect): boolean => run.venue === select.venue && run.pair === select.pair;

/** A paper engine with three runs armed; a stop removes one. */
function engine() {
  const running: Run[] = [SOL, ETH, BTC];
  const find = (select?: PaperStatusSelect): Run | undefined =>
    select === undefined ? running[0] : running.find((run) => same(run, select));
  const client = {
    getStatus: vi.fn(async (select?: PaperStatusSelect) => {
      const run = find(select);
      return run === undefined
        ? { schema_version: "1", armed: false, armed_count: running.length }
        : { schema_version: "1", armed: true, ...run, mode: "paper", entries_paused: false, armed_count: running.length };
    }),
    getPosition: vi.fn(async (select?: PaperStatusSelect) => ({
      schema_version: "1",
      armed: true,
      ...(find(select) ?? SOL),
      mode: "paper",
      free_cash: "1000",
      holdings: [],
      as_of_run: "run",
    })),
    getDetails: vi.fn(async (select?: PaperStatusSelect) => ({
      schema_version: "1",
      armed: true,
      ...(find(select) ?? SOL),
      risk_cap_pct: "25",
      resting_stop: null,
    })),
    listFleet: vi.fn(async () => ({
      schema_version: "1",
      armed: running.length > 0,
      armed_count: running.length,
      deployments: running.map((run) => ({
        ...run,
        mode: "paper",
        entries_paused: false,
        last_tick_ts_ms: null,
        last_tick_result: "no tick yet",
        last_refusal_code: null,
        detail_href: `/?view=workstation&venue=${run.venue}&pair=${run.pair}`,
      })),
    })),
    listFleetFreshness: vi.fn(async () => ({ schema_version: "1", feeds: [] })),
    listArmed: vi.fn(async () => ({
      schema_version: "1",
      armed: running.length > 0,
      records: running.map((run) => ({ ...run, mode: "paper", entries_paused: false })),
    })),
    listForwardLedger: vi.fn(async () => ({
      schema_version: "1",
      mode: "paper",
      order: "forward",
      presentation: "local_evidence",
      disclaimer: "Paper evidence — not live P&L",
      events: [],
    })),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(async (venue: string, pair: string) => {
      running.splice(running.findIndex((run) => same(run, { venue, pair })), 1);
      return { schema_version: "1", code: "disarmed", ok: true, message: "disarmed", effect: "changed" };
    }),
  };
  return client as typeof client &
    PaperClient &
    PaperArmedClient &
    FleetArmedClient &
    FleetFreshnessClient &
    ForwardPaperLedgerClient;
}

function stubHttpReads(): void {
  const bodies: Record<string, unknown> = {
    "/api/v1/paper/history": { schema_version: "1", runs: [] },
    "/api/v1/paper/left-in-place": { schema_version: "1", runs: [] },
    "/api/v1/portfolio/history": { schema_version: "1", equity: [], deployments: [] },
    "/api/v1/operations/unresolved-orders": { schema_version: "1", orders: [] },
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input instanceof Request ? input.url : input).split("?")[0];
      if (path in bodies) {
        return new Response(JSON.stringify(bodies[path]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      throw new TypeError("Failed to fetch");
    }),
  );
}

async function openRun(): Promise<ReturnType<typeof engine>> {
  chooseAdvancedRunMode();
  stubHttpReads();
  const client = engine();
  render(<WorkstationShell paperClient={client} />);
  await act(async () => {
    await Promise.resolve();
  });
  clickShellNav("Run");
  await waitFor(() => {
    expect(screen.getByTestId("paper-status-pack").textContent).toBe("mode-dca on kraken SOLUSD");
    expect(screen.getByTestId("paper-status-multi-deploy").textContent).toContain("Showing 1 of 3 armed deployments");
    expect(screen.getAllByTestId("fleet-armed-row")).toHaveLength(3);
    expect(screen.getByTestId("paper-armed-count").textContent).toBe("3 armed runs");
  });
  return client;
}

function fleetRow(run: Run): HTMLElement {
  return screen
    .getAllByTestId("fleet-armed-row")
    .find((row) => row.getAttribute("data-venue") === run.venue && row.getAttribute("data-pair") === run.pair) as HTMLElement;
}

describe("a stop elsewhere comes into view across Run", () => {
  it("a stop from the Armed fleet updates Paper status's count and the armed records", async () => {
    const client = await openRun();
    const armedReads = client.listArmed.mock.calls.length;

    fireEvent.click(within(fleetRow(BTC)).getByTestId("fleet-armed-row-disarm"));

    await waitFor(() => {
      expect(screen.getByTestId("paper-status-multi-deploy").textContent).toContain("Showing 1 of 2 armed deployments");
      expect(screen.getByTestId("paper-armed-count").textContent).toBe("2 armed runs");
      expect(screen.getAllByTestId("fleet-armed-row")).toHaveLength(2);
    });
    expect(client.disarm).toHaveBeenCalledExactlyOnceWith("binance", "BTCUSDT");
    expect(screen.getByTestId("paper-status-pack").textContent).toBe("mode-dca on kraken SOLUSD");
    // The armed records read once, on the signal.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(client.listArmed.mock.calls.length - armedReads).toBe(1);
  });

  it("a stop from the Armed paper run records updates Paper status's count and the fleet", async () => {
    const client = await openRun();
    const rows = screen.getAllByTestId("paper-armed-row");
    const btc = rows.find((row) => row.getAttribute("data-venue") === "binance") as HTMLElement;
    btc.focus();
    fireEvent.keyDown(btc, { key: "Enter" });

    fireEvent.click(screen.getByTestId("paper-armed-row-disarm"));

    await waitFor(() => {
      expect(screen.getByTestId("paper-status-multi-deploy").textContent).toContain("Showing 1 of 2 armed deployments");
      expect(screen.getAllByTestId("fleet-armed-row")).toHaveLength(2);
      expect(screen.getByTestId("paper-armed-count").textContent).toBe("2 armed runs");
    });
    expect(client.disarm).toHaveBeenCalledExactlyOnceWith("binance", "BTCUSDT");
  });
});
