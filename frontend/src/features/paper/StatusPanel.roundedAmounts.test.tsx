/**
 * Paper status rounds engine amounts for the screen only (M39.41): free
 * cash reads in the quote's cents ("under 0.01" when it is not zero but
 * rounds to it), with the exact sentence in the `title`, and the daily loss
 * limit's amount reads in cents without ".00". Fixture numbers only, not
 * market performance.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";
import type { PaperClient, PaperDailyLossLimit, PaperDetails, PaperPosition, PaperStatus } from "./client";
import type { RehearsalClient } from "./rehearsalClient";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const STATUS: PaperStatus = {
  schema_version: "1",
  armed: true,
  venue: "kraken",
  pair: "DOGEUSD",
  entries_paused: false,
  mode: "paper",
  pack_id: "doge-trend",
};

function position(extra: Partial<PaperPosition> = {}): PaperPosition {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "DOGEUSD",
    mode: "paper",
    free_cash: "250.50",
    holdings: [{ symbol: "DOGE", qty: "2153.12345000" }],
    as_of_run: "kraken:doge-trend:DOGEUSD",
    ...extra,
  };
}

function details(extra: Partial<PaperDetails> = {}): PaperDetails {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "DOGEUSD",
    pack_id: "doge-trend",
    starting_cash: "1234.5678",
    risk_cap_pct: "33",
    resting_stop: "0.0812",
    ...extra,
  };
}

function lossLimit(extra: Partial<PaperDailyLossLimit> = {}): PaperDailyLossLimit {
  return {
    schema_version: "1",
    armed: true,
    venue: "kraken",
    pair: "DOGEUSD",
    mode: "paper",
    daily_loss_limit_pct: "5",
    limit_amount: "61.72839",
    code: null,
    reason: null,
    ...extra,
  };
}

function rehearsalIdle(): RehearsalClient {
  return {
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
  } as RehearsalClient;
}

function makeClient(overrides: Partial<PaperClient> = {}): PaperClient {
  return {
    getStatus: vi.fn().mockResolvedValue(STATUS),
    getPosition: vi.fn().mockResolvedValue(position()),
    getDetails: vi.fn().mockResolvedValue(details()),
    getDailyLossLimit: vi.fn().mockResolvedValue(lossLimit()),
    pauseEntries: vi.fn(),
    resumeEntries: vi.fn(),
    disarm: vi.fn(),
    createRehearsalClient: () => rehearsalIdle(),
    ...overrides,
  } as PaperClient;
}

describe("Paper status shows engine amounts rounded for the screen", () => {
  it("rounds free cash to the quote's cents and keeps the exact sentence in the title", async () => {
    render(<StatusPanel client={makeClient({ getPosition: vi.fn().mockResolvedValue(position({ free_cash: "670.0054152" })) })} />);

    const owned = await screen.findByTestId("paper-position");
    expect(owned.textContent).toMatch(/ — free cash 670\.01 USD$/);
    expect(owned.textContent).not.toContain("670.0054152");
    expect(owned.getAttribute("title")).toMatch(/ — free cash 670\.0054152 USD$/);
  });

  it("says free cash under a cent is under 0.01, and a true zero is 0.00", async () => {
    render(<StatusPanel client={makeClient({ getPosition: vi.fn().mockResolvedValue(position({ free_cash: "0.000844600" })) })} />);
    const owned = await screen.findByTestId("paper-position");
    expect(owned.textContent).toMatch(/ — free cash under 0\.01 USD$/);
    expect(owned.getAttribute("title")).toMatch(/ — free cash 0\.000844600 USD$/);

    cleanup();
    render(<StatusPanel client={makeClient({ getPosition: vi.fn().mockResolvedValue(position({ free_cash: "0" })) })} />);
    expect((await screen.findByTestId("paper-position")).textContent).toMatch(/ — free cash 0\.00 USD$/);
  });

  it("reads the daily loss limit's amount in cents, without .00 for a whole amount", async () => {
    render(<StatusPanel client={makeClient()} />);
    fireEvent.click(await screen.findByTestId("paper-daily-loss-limit-toggle"));

    const state = await screen.findByTestId("paper-daily-loss-limit-state");
    expect(state.textContent).toContain("Limit: 5% of starting cash (61.73).");

    cleanup();
    render(<StatusPanel client={makeClient({ getDailyLossLimit: vi.fn().mockResolvedValue(lossLimit({ limit_amount: "50.000" })) })} />);
    fireEvent.click(await screen.findByTestId("paper-daily-loss-limit-toggle"));
    expect((await screen.findByTestId("paper-daily-loss-limit-state")).textContent).toContain(
      "Limit: 5% of starting cash (50).",
    );
  });
});
