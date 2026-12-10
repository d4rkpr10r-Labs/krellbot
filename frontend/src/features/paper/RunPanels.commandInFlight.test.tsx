/**
 * Selecting Run again refreshes each Run panel once, but never while a
 * command is in flight in that panel: Paper status's pause, stop, close,
 * raise stop or arm, and the fleet's and armed records' row commands. That
 * command ends with its own read. Each panel's reads run once per selection
 * and never on a re-render that is not one.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ArmedRecordsList } from "./ArmedRecordsList";
import { FleetArmedList } from "./FleetArmedList";
import { ForwardPaperLedgerPanel } from "./ForwardPaperLedgerPanel";
import { LastRunsPanel } from "./LastRunsPanel";
import { StatusPanel } from "./StatusPanel";
import type {
  FleetArmedClient,
  FleetFreshnessClient,
  ForwardPaperLedgerClient,
  PaperArmedClient,
  PaperClient,
  PaperCommandResult,
  PaperRunsClient,
  PaperStatus,
} from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const MARKET = { venue: "kraken", pair: "SOLUSD" };

function ok(code: string): PaperCommandResult {
  return {
    schema_version: "1",
    code,
    ok: true,
    message: "ok",
    effect: "changed",
    revision_before: "a",
    revision_after: "b",
  };
}

/** A command that waits until the test lets it finish. */
function heldCommand(): { command: ReturnType<typeof vi.fn>; finish: () => void } {
  let finish: () => void = () => undefined;
  const command = vi.fn(
    () =>
      new Promise<PaperCommandResult>((resolve) => {
        finish = () => resolve(ok("entries_paused"));
      }),
  );
  return { command, finish: () => finish() };
}

async function settle(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
}

function armedStatusClient(overrides: { pauseEntries?: ReturnType<typeof vi.fn> } = {}) {
  const client = {
    getStatus: vi.fn(
      async (): Promise<PaperStatus> => ({
        schema_version: "1",
        armed: true,
        ...MARKET,
        mode: "paper",
        pack_id: "mode-dca",
        entries_paused: false,
      }),
    ),
    getPosition: vi.fn(async () => ({
      schema_version: "1",
      armed: true,
      ...MARKET,
      mode: "paper",
      free_cash: "1000",
      holdings: [],
      as_of_run: "kraken:mode-dca:SOLUSD",
    })),
    getDetails: vi.fn(async () => ({ schema_version: "1", armed: true, ...MARKET, resting_stop: null })),
    getChart: vi.fn(async () => ({
      schema_version: "1",
      armed: true,
      ...MARKET,
      pnl: [],
      position: [],
      marks: [],
    })),
    pauseEntries: vi.fn(async () => ok("entries_paused")),
    resumeEntries: vi.fn(async () => ok("entries_resumed")),
    disarm: vi.fn(async () => ok("disarmed")),
    ...overrides,
  };
  return client as typeof client & PaperClient;
}

describe("Paper status refreshes once per selection, never during a command", () => {
  it("re-reads status, position, resting stop and the P&L and position charts once per bump", async () => {
    const client = armedStatusClient();
    const view = render(<StatusPanel client={client} refreshKey={0} />);
    await waitFor(() => {
      expect(screen.getByTestId("paper-position").textContent).toBe(
        "Owned position: no open position — free cash 1,000.00 USD",
      );
    });
    await settle();
    const reads = () => [
      client.getStatus.mock.calls.length,
      client.getPosition.mock.calls.length,
      client.getDetails.mock.calls.length,
      client.getChart.mock.calls.length,
    ];
    expect(reads()).toEqual([1, 1, 1, 1]);

    view.rerender(<StatusPanel client={client} refreshKey={0} />);
    await settle();
    expect(reads()).toEqual([1, 1, 1, 1]);

    view.rerender(<StatusPanel client={client} refreshKey={1} />);
    await waitFor(() => {
      expect(reads()).toEqual([2, 2, 2, 2]);
    });
    await settle();
    expect(reads()).toEqual([2, 2, 2, 2]);
  });

  it("re-reads an open daily loss limit once per bump, and a closed one not at all", async () => {
    const reads: string[] = [];
    const held = {
      schema_version: "1",
      armed: true,
      ...MARKET,
      mode: "paper",
      daily_loss_limit_pct: "50",
      limit_amount: "500",
      code: null,
      reason: null,
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (!url.startsWith("/api/v1/paper/daily-loss-limit")) {
          throw new TypeError("Failed to fetch");
        }
        reads.push(url);
        const body = reads.length === 1 ? held : { ...held, code: "daily_loss_limit" };
        return { ok: true, status: 200, json: async () => body } as Response;
      }),
    );
    try {
      const client = armedStatusClient();
      const view = render(<StatusPanel client={client} refreshKey={0} />);
      await screen.findByTestId("paper-daily-loss-limit-toggle");
      await settle();
      // Closed: a bump reads nothing for it.
      view.rerender(<StatusPanel client={client} refreshKey={1} />);
      await settle();
      expect(reads).toHaveLength(0);

      fireEvent.click(screen.getByTestId("paper-daily-loss-limit-toggle"));
      await waitFor(() => {
        expect(screen.getByTestId("paper-daily-loss-limit-state").textContent).toBe(
          "Limit: 50% of starting cash (500). When today's loss reaches it, new buys stop until 00:00 UTC; exits and stops keep running.",
        );
      });
      expect(reads).toHaveLength(1);
      view.rerender(<StatusPanel client={client} refreshKey={1} />);
      await settle();
      expect(reads).toHaveLength(1);

      view.rerender(<StatusPanel client={client} refreshKey={2} />);
      await waitFor(() => {
        expect(screen.getByTestId("paper-daily-loss-limit-state").textContent).toBe(
          "New buys held until 00:00 UTC: today's loss reached the limit of 50% of starting cash (500). Exits and stops keep running.",
        );
      });
      await settle();
      expect(reads).toHaveLength(2);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("skips the refresh while a command is in flight; the command's own read follows", async () => {
    const pause = heldCommand();
    const client = armedStatusClient({ pauseEntries: pause.command });
    const view = render(<StatusPanel client={client} refreshKey={0} />);
    await waitFor(() => {
      expect(screen.getByTestId("paper-status-entries").textContent).toBe("Entries active");
    });
    await settle();
    const status = client.getStatus.mock.calls.length;
    const chart = client.getChart.mock.calls.length;

    fireEvent.click(
      within(screen.getByTestId("paper-status-panel")).getByRole("button", { name: "Pause new buys (doesn't sell)" }),
    );
    view.rerender(<StatusPanel client={client} refreshKey={1} />);
    await settle();
    expect(client.getStatus.mock.calls.length).toBe(status);
    expect(client.getChart.mock.calls.length).toBe(chart);

    await act(async () => {
      pause.finish();
    });
    await settle();
    // The chart is not re-read for a bump that came during the command.
    expect(client.getChart.mock.calls.length).toBe(chart);
  });

  it("skips the refresh while a paper run is being started", async () => {
    let finishArm: () => void = () => undefined;
    const client = {
      getStatus: vi.fn(async (): Promise<PaperStatus> => ({ schema_version: "1", armed: false })),
      pauseEntries: vi.fn(),
      resumeEntries: vi.fn(),
      disarm: vi.fn(),
      listOwnedDrafts: vi.fn().mockResolvedValue([
        {
          schema_version: "1",
          strategy_id: "strat-1",
          revision_id: "rev-2",
          parent_revision_id: null,
          state: "validated",
          runnable: true,
          created_at: "2026-10-08T00:00:00Z",
          id: "mode-dca",
          label: "SOL DCA",
          pair: "SOLUSD",
          timeframe: "1h",
        },
      ]),
      arm: vi.fn(
        () =>
          new Promise<PaperCommandResult>((resolve) => {
            finishArm = () => resolve({ ...ok("armed"), revision_before: null, revision_after: null });
          }),
      ),
    } as unknown as PaperClient & { getStatus: ReturnType<typeof vi.fn> };
    const view = render(<StatusPanel client={client} refreshKey={0} />);
    const submit = await screen.findByTestId("paper-arm-submit");
    await waitFor(() => {
      expect((submit as HTMLButtonElement).disabled).toBe(false);
    });
    const reads = client.getStatus.mock.calls.length;
    fireEvent.click(submit);
    view.rerender(<StatusPanel client={client} refreshKey={1} />);
    await settle();
    expect(client.getStatus.mock.calls.length).toBe(reads);
    await act(async () => {
      finishArm();
    });
  });
});

function fleetRow() {
  return {
    ...MARKET,
    mode: "paper",
    pack_id: "mode-dca",
    entries_paused: false,
    last_tick_ts_ms: 1_700_000_100_000,
    last_tick_result: "3 ticks, no refusal",
    last_refusal_code: null,
    detail_href: "/?view=workstation&venue=kraken&pair=SOLUSD",
  };
}

describe("the fleet refreshes once per selection, never during a row command", () => {
  it("re-runs its reads once per bump and skips one that comes during a row command", async () => {
    const pause = heldCommand();
    const listFleet = vi.fn(async () => ({ schema_version: "1", armed: true, deployments: [fleetRow()] }));
    const listFleetFreshness = vi.fn(async () => ({ schema_version: "1", feeds: [] }));
    const client = { listFleet, listFleetFreshness, pauseEntries: pause.command } as unknown as FleetArmedClient &
      FleetFreshnessClient;
    const view = render(<FleetArmedList client={client} runRefreshKey={0} />);
    await screen.findByTestId("fleet-armed-row");
    await settle();
    expect(listFleet).toHaveBeenCalledTimes(1);
    expect(listFleetFreshness).toHaveBeenCalledTimes(1);

    view.rerender(<FleetArmedList client={client} runRefreshKey={0} />);
    await settle();
    expect(listFleet).toHaveBeenCalledTimes(1);

    view.rerender(<FleetArmedList client={client} runRefreshKey={1} />);
    await waitFor(() => {
      expect(listFleet).toHaveBeenCalledTimes(2);
      expect(listFleetFreshness).toHaveBeenCalledTimes(2);
    });

    await settle();
    fireEvent.click(screen.getByTestId("fleet-armed-row-pause"));
    view.rerender(<FleetArmedList client={client} runRefreshKey={2} />);
    await settle();
    expect(listFleet).toHaveBeenCalledTimes(2);
    await act(async () => {
      pause.finish();
    });
    await settle();
    // The command's own read-back, not the skipped refresh.
    expect(listFleet).toHaveBeenCalledTimes(3);
  });
});

describe("the armed records refresh once per selection, never during a row command", () => {
  it("re-reads once per bump and skips one that comes during a row command", async () => {
    const pause = heldCommand();
    const client = {
      listArmed: vi.fn(async () => ({
        schema_version: "1",
        armed: true,
        records: [{ ...MARKET, mode: "paper", pack_id: "mode-dca", entries_paused: false }],
      })),
      getStatus: vi.fn(),
      pauseEntries: pause.command,
      resumeEntries: vi.fn(),
      disarm: vi.fn(),
    } as unknown as PaperClient & PaperArmedClient & { listArmed: ReturnType<typeof vi.fn> };
    const view = render(<ArmedRecordsList client={client} runRefreshKey={0} />);
    const row = await screen.findByTestId("paper-armed-row");
    await settle();
    expect(client.listArmed).toHaveBeenCalledTimes(1);

    view.rerender(<ArmedRecordsList client={client} runRefreshKey={0} />);
    await settle();
    expect(client.listArmed).toHaveBeenCalledTimes(1);

    view.rerender(<ArmedRecordsList client={client} runRefreshKey={1} />);
    await waitFor(() => {
      expect(client.listArmed).toHaveBeenCalledTimes(2);
    });
    await settle();

    fireEvent.click(row);
    fireEvent.click(await screen.findByTestId("paper-armed-row-pause"));
    view.rerender(<ArmedRecordsList client={client} runRefreshKey={2} />);
    await settle();
    expect(client.listArmed).toHaveBeenCalledTimes(2);
    await act(async () => {
      pause.finish();
    });
  });
});

describe("Paper runs and the ledger refresh once per selection", () => {
  it("Paper runs re-read once per bump, and never on a re-render that is not one", async () => {
    const client = {
      getStatus: vi.fn(),
      pauseEntries: vi.fn(),
      resumeEntries: vi.fn(),
      disarm: vi.fn(),
      listRuns: vi.fn(async () => ({ schema_version: "1", runs: [] })),
    } as unknown as PaperClient & PaperRunsClient & { listRuns: ReturnType<typeof vi.fn> };
    const view = render(<LastRunsPanel client={client} refreshKey={0} />);
    await screen.findByTestId("paper-last-runs-empty");
    await settle();
    expect(client.listRuns).toHaveBeenCalledTimes(1);
    view.rerender(<LastRunsPanel client={client} refreshKey={0} />);
    await settle();
    expect(client.listRuns).toHaveBeenCalledTimes(1);
    view.rerender(<LastRunsPanel client={client} refreshKey={1} />);
    await waitFor(() => {
      expect(client.listRuns).toHaveBeenCalledTimes(2);
    });
    await settle();
    expect(client.listRuns).toHaveBeenCalledTimes(2);
  });

  it("the ledger re-reads once per bump, and never on a re-render that is not one", async () => {
    const client = {
      listForwardLedger: vi.fn(async () => ({
        schema_version: "1",
        mode: "paper",
        order: "forward",
        presentation: "local_evidence",
        disclaimer: "Paper evidence — not live P&L",
        events: [],
      })),
    } as ForwardPaperLedgerClient & { listForwardLedger: ReturnType<typeof vi.fn> };
    const view = render(<ForwardPaperLedgerPanel client={client} refreshKey={0} />);
    await screen.findByTestId("paper-forward-ledger-empty");
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);
    view.rerender(<ForwardPaperLedgerPanel client={client} refreshKey={0} />);
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(1);
    view.rerender(<ForwardPaperLedgerPanel client={client} refreshKey={1} />);
    await waitFor(() => {
      expect(client.listForwardLedger).toHaveBeenCalledTimes(2);
    });
    await settle();
    expect(client.listForwardLedger).toHaveBeenCalledTimes(2);
  });
});
