/**
 * The fleet reads held buys as held (M39.36). Each row's Entries reads the
 * engine's daily-loss-limit read for that row's market beside
 * `entries_paused`, so a run the limit holds never says "Entries active".
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FleetArmedList } from "./FleetArmedList";
import type { FleetArmedDeployment, FleetArmedView, PaperDailyLossLimit } from "./client";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function deployment(over: Partial<FleetArmedDeployment> = {}): FleetArmedDeployment {
  return {
    venue: "kraken",
    pair: "SOLUSD",
    mode: "paper",
    pack_id: "mode-dca",
    entries_paused: false,
    last_tick_ts_ms: 1_772_492_400_000,
    last_tick_result: "15 ticks, last refusal daily_loss_limit",
    last_refusal_code: "daily_loss_limit",
    detail_href: "/?view=workstation&venue=kraken&pair=SOLUSD",
    ...over,
  };
}

function view(rows: FleetArmedDeployment[]): FleetArmedView {
  return { schema_version: "1", armed: rows.length > 0, armed_count: rows.length, deployments: rows };
}

function limitRead(venue: string, pair: string, code: string | null): PaperDailyLossLimit {
  return {
    schema_version: "1",
    armed: true,
    venue,
    pair,
    mode: "paper",
    daily_loss_limit_pct: "50",
    limit_amount: "500",
    code,
    reason: null,
  };
}

const HELD = "New buys held until 00:00 UTC (daily loss limit)";

function rowFor(venue: string, pair: string): HTMLElement {
  const row = screen
    .getAllByTestId("fleet-armed-row")
    .find((el) => el.getAttribute("data-venue") === venue && el.getAttribute("data-pair") === pair);
  if (!row) throw new Error(`no fleet row for ${venue} ${pair}`);
  return row;
}

describe("fleet Entries", () => {
  it("reads each row's hold for its own market: held, paused and held, or active", async () => {
    const rows = [
      deployment(),
      deployment({ venue: "coinbase", pair: "ETH-USD", pack_id: "eth-breakout", entries_paused: true }),
      deployment({ venue: "binance", pair: "BTCUSDT", pack_id: "btc-sma", last_refusal_code: null }),
    ];
    const getDailyLossLimit = vi.fn(async ({ venue, pair }: { venue: string; pair: string }) =>
      limitRead(venue, pair, venue === "binance" ? null : "daily_loss_limit"),
    );
    render(<FleetArmedList client={{ listFleet: vi.fn().mockResolvedValue(view(rows)), getDailyLossLimit }} />);

    await waitFor(() => {
      expect(within(rowFor("kraken", "SOLUSD")).getByTestId("fleet-armed-entries").textContent).toBe(HELD);
    });
    expect(within(rowFor("coinbase", "ETH-USD")).getByTestId("fleet-armed-entries").textContent).toBe(
      `Entries paused. ${HELD}`,
    );
    expect(within(rowFor("binance", "BTCUSDT")).getByTestId("fleet-armed-entries").textContent).toBe(
      "Entries active",
    );
    // The held sentence wraps at word boundaries in a narrow (390 px) cell; a short chip keeps one line.
    expect(within(rowFor("kraken", "SOLUSD")).getByTestId("fleet-armed-entries").className).toContain(
      "kbot-fleet__chip--wrap",
    );
    expect(within(rowFor("binance", "BTCUSDT")).getByTestId("fleet-armed-entries").className).not.toContain(
      "kbot-fleet__chip--wrap",
    );
    expect(getDailyLossLimit).toHaveBeenCalledWith({ venue: "kraken", pair: "SOLUSD" });
    expect(getDailyLossLimit).toHaveBeenCalledWith({ venue: "coinbase", pair: "ETH-USD" });
    expect(getDailyLossLimit).toHaveBeenCalledWith({ venue: "binance", pair: "BTCUSDT" });
  });

  it("shows the hold on the selected run's detail too", async () => {
    const getDailyLossLimit = vi.fn(async () => limitRead("kraken", "SOLUSD", "daily_loss_limit"));
    render(
      <FleetArmedList client={{ listFleet: vi.fn().mockResolvedValue(view([deployment()])), getDailyLossLimit }} />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("fleet-armed-entries").textContent).toBe(HELD);
    });

    fireEvent.click(rowFor("kraken", "SOLUSD"));

    await waitFor(() => {
      expect(screen.getByTestId("fleet-armed-selected-entries").textContent).toBe(HELD);
    });
  });

  it("reads the holds again when Run is selected again, on the shell's run refresh key", async () => {
    const listFleet = vi.fn(async () => view([deployment()]));
    const getDailyLossLimit = vi
      .fn()
      .mockResolvedValueOnce(limitRead("kraken", "SOLUSD", null))
      .mockResolvedValue(limitRead("kraken", "SOLUSD", "daily_loss_limit"));
    const fleetClient = { listFleet, getDailyLossLimit };
    const rendered = render(<FleetArmedList client={fleetClient} runRefreshKey={0} />);
    await waitFor(() => {
      expect(getDailyLossLimit).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByTestId("fleet-armed-entries").textContent).toBe("Entries active");

    rendered.rerender(<FleetArmedList client={fleetClient} runRefreshKey={1} />);

    await waitFor(() => {
      expect(screen.getByTestId("fleet-armed-entries").textContent).toBe(HELD);
    });
    expect(getDailyLossLimit).toHaveBeenCalledTimes(2);
  });

  it("keeps the old words when the client can't read the limit", async () => {
    render(<FleetArmedList client={{ listFleet: vi.fn().mockResolvedValue(view([deployment()])) }} />);
    await waitFor(() => {
      expect(screen.getByTestId("fleet-armed-entries").textContent).toBe("Entries active");
    });
  });
});
