/**
 * Paper status rounds engine amounts for the screen only (M39.41): free
 * cash reads in the quote's cents ("under 0.01" when it is not zero but
 * rounds to it), a held quantity and the resting stop read exactly as sent
 * up to 8 places and round only past 8, the exact text stays in a `title`,
 * and the daily loss limit's amount reads in cents without ".00". Fixture
 * numbers only, not market performance.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  it("shows a held quantity with 8 places or fewer exactly as sent", async () => {
    render(<StatusPanel client={makeClient({ getPosition: vi.fn().mockResolvedValue(position({ free_cash: "250.50" })) })} />);

    const owned = await screen.findByTestId("paper-position");
    expect(owned.textContent).toBe("Owned position: 2153.12345000 DOGE — free cash 250.50 USD");
    expect(owned.getAttribute("title")).toBeNull();
  });

  it("rounds a held quantity past 8 places, with the exact sentence in the title", async () => {
    const long = position({ free_cash: "250.50", holdings: [{ symbol: "DOGE", qty: "2153.123450004" }] });
    render(<StatusPanel client={makeClient({ getPosition: vi.fn().mockResolvedValue(long) })} />);

    const owned = await screen.findByTestId("paper-position");
    expect(owned.textContent).toBe("Owned position: 2153.12345 DOGE — free cash 250.50 USD");
    expect(owned.getAttribute("title")).toBe("Owned position: 2153.123450004 DOGE — free cash 250.50 USD");
  });

  it("shows a resting stop as sent up to 8 places: 0.0812 never reads 0.08, 1634.1 is not padded", async () => {
    render(<StatusPanel client={makeClient()} />);
    const stop = await screen.findByTestId("paper-resting-stop");
    await waitFor(() => expect(stop.textContent).toMatch(/^Resting stop 0\.0812 USD, as of /));
    expect(stop.querySelector("[title]")).toBeNull();

    cleanup();
    render(<StatusPanel client={makeClient({ getDetails: vi.fn().mockResolvedValue(details({ resting_stop: "1634.1" })) })} />);
    const canonical = await screen.findByTestId("paper-resting-stop");
    await waitFor(() => expect(canonical.textContent).toMatch(/^Resting stop 1634\.1 USD, as of /));
  });

  it("rounds a resting stop past 8 places and keeps the exact price in the title", async () => {
    render(<StatusPanel client={makeClient({ getDetails: vi.fn().mockResolvedValue(details({ resting_stop: "165.670000004" })) })} />);

    const stop = await screen.findByTestId("paper-resting-stop");
    await waitFor(() => expect(stop.textContent).toMatch(/^Resting stop 165\.67 USD, as of /));
    expect(stop.querySelector("[title='165.670000004 USD']")).not.toBeNull();
  });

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
