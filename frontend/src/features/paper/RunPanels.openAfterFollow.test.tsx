/**
 * Asking for a run always shows it (M39.40 review). After Paper status follows
 * a run it started (or one left running after a stop), the shell's own market
 * selection hasn't changed. A request for that same market must still win:
 * - the Armed fleet's Open detail;
 * - a link to the market, on arrival and on Back or Forward;
 * - Guided's "Watch in Advanced".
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
  PaperArmDraftSummary,
  PaperArmedClient,
  PaperArmInput,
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
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/");
});

type Run = { venue: string; pair: string; pack_id: string };

const SOL: Run = { venue: "kraken", pair: "SOLUSD", pack_id: "mode-dca" };
const ETH: Run = { venue: "coinbase", pair: "ETH-USD", pack_id: "x-eth-breakout" };
const BTC: Run = { venue: "binance", pair: "BTCUSDT", pack_id: "btc-sma-cross" };

const SOL_LINK = "/?view=workstation&venue=kraken&pair=SOLUSD";

const ethDraft: PaperArmDraftSummary = {
  revision_id: "rev-eth",
  strategy_id: "strat-eth",
  state: "validated",
  runnable: true,
  label: "ETH range breakout",
  pair: "ETH-USD",
  timeframe: "1h",
  markets: [{ venue: "coinbase", pair: "ETH-USD" }],
};

const same = (run: Run, select: PaperStatusSelect): boolean => run.venue === select.venue && run.pair === select.pair;

/** A paper engine with SOL and BTC armed; an arm adds ETH. */
function engine() {
  const running: Run[] = [SOL, BTC];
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
    listOwnedDrafts: vi.fn(async () => [ethDraft]),
    arm: vi.fn(async (input: PaperArmInput) => {
      running.push({ ...ETH, venue: input.venue });
      return { schema_version: "1", code: "armed", ok: true, message: "armed", effect: "changed" };
    }),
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

function pack(): string {
  return screen.getByTestId("paper-status-pack").textContent ?? "";
}

function fleetRow(run: Run): HTMLElement {
  return screen
    .getAllByTestId("fleet-armed-row")
    .find((row) => row.getAttribute("data-venue") === run.venue && row.getAttribute("data-pair") === run.pair) as HTMLElement;
}

/** Run, Advanced. With `url`, the person arrives by that link; otherwise from the nav. */
async function openRun(url?: string): Promise<ReturnType<typeof engine>> {
  if (url !== undefined) {
    window.history.replaceState(null, "", url);
  }
  chooseAdvancedRunMode();
  stubHttpReads();
  const client = engine();
  render(<WorkstationShell paperClient={client} />);
  await act(async () => {
    await Promise.resolve();
  });
  if (url === undefined) {
    clickShellNav("Run");
  }
  await waitFor(() => {
    expect(pack()).toBe("mode-dca on kraken SOLUSD");
    expect(screen.getAllByTestId("fleet-armed-row")).toHaveLength(2);
  });
  return client;
}

/** Start another paper run: arm ETH from Paper status, which then shows it. */
async function armEthFromPaperStatus(): Promise<void> {
  fireEvent.click(screen.getByTestId("paper-arm-another-disclosure-toggle"));
  const submit = (await screen.findByTestId("paper-arm-submit")) as HTMLButtonElement;
  await waitFor(() => expect(submit.disabled).toBe(false));
  fireEvent.click(submit);
  await waitFor(() => expect(pack()).toBe("x-eth-breakout on coinbase ETH-USD"));
}

describe("asking for a run shows it, after Paper status followed another", () => {
  it("the fleet's Open detail on the market already selected shows that run", async () => {
    await openRun();
    fireEvent.click(within(fleetRow(SOL)).getByTestId("fleet-armed-detail-link"));
    await waitFor(() => expect(window.location.search).toBe("?view=workstation&venue=kraken&pair=SOLUSD"));
    await armEthFromPaperStatus();

    fireEvent.click(within(fleetRow(SOL)).getByTestId("fleet-armed-detail-link"));

    await waitFor(() => expect(pack()).toBe("mode-dca on kraken SOLUSD"));
  });

  it("after arriving by a link, Open detail on that market shows it again", async () => {
    await openRun(SOL_LINK);
    await armEthFromPaperStatus();

    fireEvent.click(within(fleetRow(SOL)).getByTestId("fleet-armed-detail-link"));

    await waitFor(() => expect(pack()).toBe("mode-dca on kraken SOLUSD"));
  });

  it("Back or Forward to a link for that market shows it again", async () => {
    await openRun(SOL_LINK);
    fireEvent.click(within(fleetRow(SOL)).getByTestId("fleet-armed-detail-link"));
    await armEthFromPaperStatus();

    // Back: the earlier entry is the same link.
    window.history.replaceState(null, "", SOL_LINK);
    act(() => {
      window.dispatchEvent(new PopStateEvent("popstate"));
    });

    await waitFor(() => expect(pack()).toBe("mode-dca on kraken SOLUSD"));
  });

  it("Guided's Watch in Advanced for that market shows it", async () => {
    await openRun();
    fireEvent.click(within(fleetRow(SOL)).getByTestId("fleet-armed-detail-link"));
    await armEthFromPaperStatus();

    fireEvent.click(screen.getByRole("button", { name: "Guided" }));
    const runs = await screen.findByTestId("run-guided-runs");
    await waitFor(() => expect(within(runs).getAllByRole("listitem")).toHaveLength(3));
    fireEvent.click(within(screen.getByTestId("run-guided-run-kraken-SOLUSD")).getByRole("link", { name: "Watch in Advanced" }));

    await waitFor(() => expect(pack()).toBe("mode-dca on kraken SOLUSD"));
  });

  it("a run followed after its own arm stays shown until a run is asked for", async () => {
    const client = await openRun();
    await armEthFromPaperStatus();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(pack()).toBe("x-eth-breakout on coinbase ETH-USD");
    expect(client.getStatus).not.toHaveBeenLastCalledWith(undefined);
  });
});
