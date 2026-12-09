/**
 * Selecting Run while it is shown refreshes every Run panel once, through
 * the reads each panel already makes: Paper status and its position, resting
 * stop and P&L/position charts, the fleet, Paper runs, the ledger, Portfolio
 * and the armed records. Nothing re-reads when Run is not selected again (no
 * timers, no polling), and coming back to Run reads each panel once, on
 * mount.
 */
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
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

const MARKET = { venue: "kraken", pair: "SOLUSD" };

function fakePaperClient() {
  const client = {
    getStatus: vi.fn(async () => ({
      schema_version: "1",
      armed: true,
      ...MARKET,
      mode: "paper",
      pack_id: "mode-dca",
      entries_paused: false,
    })),
    getPosition: vi.fn(async () => ({
      schema_version: "1",
      armed: true,
      ...MARKET,
      mode: "paper",
      free_cash: "1000",
      holdings: [],
      as_of_run: "kraken:mode-dca:SOLUSD",
    })),
    getChart: vi.fn(async () => ({
      schema_version: "1",
      armed: true,
      ...MARKET,
      mode: "paper",
      pack_id: "mode-dca",
      starting_cash: "1000",
      pnl: [],
      position: [],
      marks: [],
    })),
    // Paper status's resting stop, and one risk cap per armed record.
    getDetails: vi.fn(async () => ({
      schema_version: "1",
      armed: true,
      ...MARKET,
      pack_id: "mode-dca",
      risk_cap_pct: "34",
      resting_stop: null,
    })),
    getHealth: vi.fn(async () => ({ armed: true, ...MARKET, state: "checked" })),
    listFleet: vi.fn(async () => ({
      schema_version: "1",
      armed: true,
      armed_count: 1,
      deployments: [
        {
          ...MARKET,
          mode: "paper",
          pack_id: "mode-dca",
          entries_paused: false,
          last_tick_ts_ms: null,
          last_tick_result: "no tick yet",
          last_refusal_code: null,
          detail_href: "/?view=workstation&venue=kraken&pair=SOLUSD",
        },
      ],
    })),
    listFleetFreshness: vi.fn(async () => ({ schema_version: "1", feeds: [] })),
    listArmed: vi.fn(async () => ({
      schema_version: "1",
      armed: true,
      records: [{ ...MARKET, mode: "paper", pack_id: "mode-dca", entries_paused: false }],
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
    disarm: vi.fn(),
  };
  return client as typeof client &
    PaperClient &
    PaperArmedClient &
    FleetArmedClient &
    FleetFreshnessClient &
    ForwardPaperLedgerClient;
}

/** Paper runs and Portfolio read over HTTP in the shell: answer those routes and count them. */
function stubHttpReads(): Record<string, number> {
  const counts: Record<string, number> = {};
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
        counts[path] = (counts[path] ?? 0) + 1;
        return new Response(JSON.stringify(bodies[path]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      throw new TypeError("Failed to fetch");
    }),
  );
  return counts;
}

type Reads = Record<string, number>;

function readsOf(client: ReturnType<typeof fakePaperClient>, http: Record<string, number>): Reads {
  return {
    status: client.getStatus.mock.calls.length,
    position: client.getPosition.mock.calls.length,
    chart: client.getChart.mock.calls.length,
    fleet: client.listFleet.mock.calls.length,
    armed: client.listArmed.mock.calls.length,
    ledger: client.listForwardLedger.mock.calls.length,
    runs: http["/api/v1/paper/history"] ?? 0,
    portfolio: http["/api/v1/portfolio/history"] ?? 0,
  };
}

function plusOne(reads: Reads): Reads {
  return Object.fromEntries(Object.entries(reads).map(([name, n]) => [name, n + 1]));
}

/** The reads that ride along with a panel's main read: resting stop and risk caps, health, freshness and the like. */
function alsoReadsOf(client: ReturnType<typeof fakePaperClient>, http: Record<string, number>): Reads {
  return {
    details: client.getDetails.mock.calls.length,
    health: client.getHealth.mock.calls.length,
    freshness: client.listFleetFreshness.mock.calls.length,
    leftInPlace: http["/api/v1/paper/left-in-place"] ?? 0,
    unresolved: http["/api/v1/operations/unresolved-orders"] ?? 0,
  };
}

/** One more of each; details twice: Paper status's resting stop and the one armed record's risk cap. */
function alsoPlusOne(reads: Reads): Reads {
  return { ...plusOne(reads), details: reads.details + 2 };
}

async function settle(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
}

async function openRun(): Promise<ReturnType<typeof fakePaperClient> & { http: Record<string, number> }> {
  chooseAdvancedRunMode();
  const http = stubHttpReads();
  const client = fakePaperClient();
  render(<WorkstationShell paperClient={client} />);
  await act(async () => {
    await Promise.resolve();
  });
  clickShellNav("Run");
  await waitFor(() => {
    expect(screen.getByTestId("paper-position").textContent).toBe(
      "Owned position: no open position — free cash 1,000.00 USD",
    );
    expect(screen.getByTestId("fleet-armed-last-result").textContent).toBe("no tick yet");
    expect(screen.getByTestId("portfolio-history-count").textContent).toBe("0 deployments");
  });
  await settle();
  return Object.assign(client, { http });
}

describe("re-selecting Run refreshes every Run panel once", () => {
  it("re-runs each panel's read exactly once per selection, and none without one", async () => {
    const client = await openRun();
    const before = readsOf(client, client.http);
    const alsoBefore = alsoReadsOf(client, client.http);
    for (const [name, n] of Object.entries(before)) {
      expect(n, `${name} read on mount`).toBe(1);
    }

    // Nothing re-reads while Run is not selected again.
    await settle();
    await settle();
    expect(readsOf(client, client.http)).toEqual(before);
    expect(alsoReadsOf(client, client.http)).toEqual(alsoBefore);

    clickShellNav("Run");
    await waitFor(() => {
      expect(readsOf(client, client.http)).toEqual(plusOne(before));
      expect(alsoReadsOf(client, client.http)).toEqual(alsoPlusOne(alsoBefore));
    });
    await settle();
    expect(readsOf(client, client.http)).toEqual(plusOne(before));
    expect(alsoReadsOf(client, client.http)).toEqual(alsoPlusOne(alsoBefore));

    clickShellNav("Run");
    await waitFor(() => {
      expect(readsOf(client, client.http)).toEqual(plusOne(plusOne(before)));
      expect(alsoReadsOf(client, client.http)).toEqual(alsoPlusOne(alsoPlusOne(alsoBefore)));
    });
    await settle();
    expect(readsOf(client, client.http)).toEqual(plusOne(plusOne(before)));
    expect(alsoReadsOf(client, client.http)).toEqual(alsoPlusOne(alsoPlusOne(alsoBefore)));
  });

  it("coming back to Run reads each panel once, on mount", async () => {
    const client = await openRun();
    const before = readsOf(client, client.http);
    clickShellNav("Operations");
    await settle();
    clickShellNav("Run");
    await waitFor(() => {
      expect(readsOf(client, client.http)).toEqual(plusOne(before));
    });
    await settle();
    expect(readsOf(client, client.http)).toEqual(plusOne(before));
  });
});
