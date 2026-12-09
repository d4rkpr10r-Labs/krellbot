/**
 * The armed paper status shows the paper P&L ledger for its market as a new
 * element beside the 'Owned position' sentence (M30.1). The sentence stays
 * word for word, the resting stop stays its very next element, and a client
 * that cannot read the ledger shows none and reads nothing.
 */
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperPnlLedger, PaperPosition, PaperStatus } from "./client";
import type { RehearsalClient } from "./rehearsalClient";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const OWNED_SENTENCE = "Owned position: 5 SUI — free cash 2,480.50 USD";

function armedStatus(): PaperStatus {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    entries_paused: false,
    mode: "paper",
    pack_id: "trend-follow",
  };
}

function position(): PaperPosition {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "SUIUSD",
    mode: "paper",
    free_cash: "2480.50",
    holdings: [{ symbol: "SUI", qty: "5" }],
    as_of_run: "kraken:trend-follow:SUIUSD",
  };
}

function ledger(): PaperPnlLedger {
  return {
    schema_version: "1",
    mode: "paper",
    disclaimer: "Paper ledger from simulated fills, not live P&L",
    venue: "kraken",
    pair: "SUIUSD",
    mark_source: "last_paper_fill",
    status: "matches",
    runs: [
      {
        pack_id: "trend-follow",
        pair: "SUIUSD",
        armed: true,
        base: "SUI",
        quote: "USD",
        starting_cash: "2500",
        funded_wallet: true,
        fills: 1,
        stop_fills: 0,
        owned_qty: "5",
        average_cost: "3.9",
        cost_basis: "19.5",
        realized_pnl: "0",
        fees: "0.078",
        fees_on_buys: "0.078",
        fees_on_sells: "0",
        fee_source: "recorded",
        mark: { source: "last_paper_fill", price: "3.9", ts_ms: 1_772_409_600_000, side: "buy", own_fill: true },
        unrealized_pnl: "0",
        net_pnl: "-0.078",
        wallet_qty: "5",
        external_qty: "0",
        quantity_check: { status: "matches", journal_qty: "5", fills_qty: "5", difference: "0" },
        wallet_check: { status: "matches", owned_qty: "5", wallet_qty: "5", shortfall: "0" },
        figures: { status: "complete", reasons: [] },
      },
    ],
    wallet: {
      exists: true,
      starting_cash: "2500",
      starting_cash_quote: "USD",
      starting_cash_reason: null,
      funded_by: { pack_id: "trend-follow", pair: "SUIUSD" },
      fills: 1,
      unlinked_fills: 0,
      rows: [
        {
          asset: "USD",
          kind: "cash",
          expected: "2480.422",
          actual: "2480.422",
          difference: "0",
          status: "matches",
          reason: null,
          starting_cash: "2500",
          shortfall: null,
        },
      ],
    },
    skipped_fills: 0,
    notes: [],
  };
}

function makeClient(overrides: Partial<PaperClient> = {}): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue(armedStatus()),
    getPosition: vi.fn().mockResolvedValue(position()),
    getDetails: vi.fn().mockResolvedValue({
      schema_version: "1",
      armed: true,
      venue: "kraken",
      pair: "SUIUSD",
      pack_id: "trend-follow",
      starting_cash: "2500",
      risk_cap_pct: "100",
      resting_stop: "3.8",
    }),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    createRehearsalClient: () =>
      ({
        getStatus: vi.fn().mockResolvedValue({
          schema_version: "1",
          label: "SYNTHETIC PAPER REHEARSAL — simulated fixture, not market data",
          status: "idle",
          cursor: 0,
          total_bars: 20,
          balances: { USD: "1000" },
          position: "0",
          resting_stop: null,
          recent_fills: [],
        }),
        start: vi.fn(),
        pause: vi.fn(),
        resume: vi.fn(),
        exit: vi.fn(),
        stop: vi.fn(),
      }) as RehearsalClient,
    ...overrides,
  } as PaperClient;
}

describe("StatusPanel paper P&L ledger", () => {
  it("shows this market's ledger beside the unchanged Owned position sentence", async () => {
    const getPnlLedger = vi.fn().mockResolvedValue(ledger());
    render(<StatusPanel client={makeClient({ getPnlLedger })} />);

    await waitFor(() => {
      expect(screen.getByTestId("paper-pnl-ledger-check").textContent).toBe(
        "Matches the paper wallet: it holds 2,480.42 USD, as the fills say.",
      );
    });
    const panel = screen.getByTestId("paper-pnl-ledger");
    expect(within(panel).getByTestId("paper-pnl-ledger-realized").textContent).toBe("Realized0.00 USD");
    expect(getPnlLedger).toHaveBeenCalledWith({ venue: "kraken", pair: "SUIUSD" });

    const owned = await screen.findByTestId("paper-position");
    const stop = screen.getByTestId("paper-resting-stop");
    expect(owned.textContent).toBe(OWNED_SENTENCE);
    // The sentence and its stop line keep their places; the ledger follows them, never inside.
    expect(owned.nextElementSibling).toBe(stop);
    expect(stop.nextElementSibling).toBe(panel);
    expect(owned.contains(panel)).toBe(false);
  });

  it("shows no ledger, and reads nothing, for a client that cannot read one", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<StatusPanel client={makeClient()} />);

    expect((await screen.findByTestId("paper-position")).textContent).toBe(OWNED_SENTENCE);
    expect(screen.queryByTestId("paper-pnl-ledger")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
